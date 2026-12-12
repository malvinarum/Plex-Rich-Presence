import sys
import os
import time
import json
import threading
import webbrowser
import requests
import logging
import uuid
import base64
import ctypes
import ctypes.wintypes
import winreg

# Verify HTTPS against the Windows certificate store instead of Python's bundled list, so PlexRPC works
# behind antivirus HTTPS scanning (Avast, Kaspersky, ...) and company proxies. Certificates are still checked.
try:
    import truststore
    truststore.inject_into_ssl()
except Exception as _e:  # never block startup over this; fall back to the bundled list
    print(f"truststore unavailable: {_e}")

from plexapi.myplex import MyPlexAccount
from plexapi.server import PlexServer
from pypresence import Presence, ActivityType

import discord_ipc
import update_dialog
import updater
from plexrpc_api import ApiClient

# Discord's new "Phoenix" client breaks pypresence's pipe lookup on Windows; see discord_ipc.py
discord_ipc.apply_patch()

# StatusDisplayType lets Discord show the media title in the short status ("Watching Movie Title")
# instead of the app name ("Watching Plex"). Only available in recent pypresence versions.
try:
    from pypresence import StatusDisplayType
except ImportError:
    try:
        from pypresence.types import StatusDisplayType
    except ImportError:
        StatusDisplayType = None
import pystray
from PIL import Image, ImageTk, ImageDraw
import tkinter as tk
from tkinter import ttk, messagebox

# --- CONFIGURATION ---
API_URL = "YOUR_API_URL_HERE"
APP_NAME = "PlexRPC"
VERSION = "2.6.0"

# Unfrozen (development) runs may point at another API without editing the placeholder.
if not getattr(sys, 'frozen', False) and os.getenv('PLEXRPC_API_URL'):
    API_URL = os.environ['PLEXRPC_API_URL']

# --- CONFIG FETCH BACKOFF (seconds) ---
CONFIG_BACKOFF_START = 15
CONFIG_BACKOFF_MAX = 5 * 60
CONFIG_RETRY_WHEN_CONNECTED = 15 * 60  # config failed but we already have a Discord id: no hurry

# Windows MessageBox flags
MB_YESNO, MB_ICONINFORMATION, MB_ICONWARNING, MB_ICONERROR = 0x04, 0x40, 0x30, 0x10
MB_SETFOREGROUND, MB_TOPMOST, IDYES = 0x10000, 0x40000, 6


def message_box(text, title=APP_NAME, flags=MB_ICONINFORMATION):
    """Thread-safe native dialog (Tkinter must not run on pystray's threads)."""
    return ctypes.windll.user32.MessageBoxW(0, text, title, flags | MB_SETFOREGROUND | MB_TOPMOST)


# --- ASSET RESOURCE HELPER ---
def resource_path(relative_path):
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)


# Paths
APP_DIR = os.path.dirname(os.path.abspath(__file__))
if getattr(sys, 'frozen', False):
    APP_DIR = os.path.dirname(sys.executable)

CONFIG_DIR = os.path.join(os.getenv('APPDATA'), APP_NAME)
CONFIG_FILE = os.path.join(CONFIG_DIR, 'config.json')
LOG_FILE = os.path.join(CONFIG_DIR, 'app.log')

ICON_ICO = resource_path(os.path.join('assets', 'icon.ico'))
ICON_PNG = resource_path(os.path.join('assets', 'icon.png'))

# --- LOGGING SETUP ---
if not os.path.exists(CONFIG_DIR): os.makedirs(CONFIG_DIR)

if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 5 * 1024 * 1024:
    try:
        os.remove(LOG_FILE)
    except Exception:
        pass

log_handlers = [logging.FileHandler(LOG_FILE), logging.StreamHandler(sys.stdout)]
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s', handlers=log_handlers)

# plexapi logs every unreachable server address as an ERROR during discovery, even when another
# address connects fine. We log connection outcomes ourselves, so keep only its critical messages.
logging.getLogger('plexapi').setLevel(logging.CRITICAL)

PLEX_DIRECT_TIMEOUT = 5  # seconds to try the saved server address before falling back to discovery


# --- SINGLE INSTANCE GUARD ---
_instance_mutex = None  # Keep a reference so the handle lives as long as the process


def acquire_single_instance(wait_seconds=0):
    """Returns True if this is the only running PlexRPC instance (per Windows session).

    After a self-update the old process may still hold the mutex for a moment, so the new one
    can wait up to `wait_seconds` for it to go away.
    """
    global _instance_mutex
    ERROR_ALREADY_EXISTS = 183
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.wintypes.BOOL, ctypes.wintypes.LPCWSTR]
    kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
    deadline = time.time() + wait_seconds
    while True:
        handle = kernel32.CreateMutexW(None, False, f"Local\\{APP_NAME}_SingleInstance")
        if not handle:
            return True  # If the guard itself fails, don't block the app from starting
        if ctypes.get_last_error() != ERROR_ALREADY_EXISTS:
            _instance_mutex = handle
            return True
        kernel32.CloseHandle(handle)
        if time.time() >= deadline:
            return False
        time.sleep(0.5)


def dark_title_bar(window):
    try:
        window.update()
        DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        set_window_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
        get_parent = ctypes.windll.user32.GetParent
        hwnd = get_parent(window.winfo_id())
        value = ctypes.c_int(2)
        set_window_attribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(value), ctypes.sizeof(value))
    except Exception:
        pass


def set_startup(enable=True):
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_ALL_ACCESS)
        if enable:
            exe_path = sys.executable if getattr(sys, 'frozen',
                                                 False) else f'"{sys.executable}" "{os.path.abspath(__file__)}"'
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, exe_path)
            logging.info("Added to startup.")
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
                logging.info("Removed from startup.")
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
    except Exception as e:
        logging.error(f"Failed to change startup: {e}")


def is_startup_enabled():
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                             winreg.KEY_READ)
        winreg.QueryValueEx(key, APP_NAME)
        winreg.CloseKey(key)
        return True
    except:
        return False


# --- 🔐 DPAPI TOKEN ENCRYPTION (Windows, per-user, no extra dependencies) ---
class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


CRYPTPROTECT_UI_FORBIDDEN = 0x01


def _dpapi_call(func, data, description=None):
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    if not func(ctypes.byref(blob_in), description, None, None, None,
                CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def protect_secret(plaintext):
    """Encrypts a string so only the current Windows user on this machine can decrypt it."""
    enc = _dpapi_call(ctypes.windll.crypt32.CryptProtectData, plaintext.encode('utf-8'), APP_NAME)
    return base64.b64encode(enc).decode('ascii')


def unprotect_secret(encoded):
    dec = _dpapi_call(ctypes.windll.crypt32.CryptUnprotectData, base64.b64decode(encoded))
    return dec.decode('utf-8')


# --- CONFIG FILE HELPERS ---
def write_config(data):
    """Writes config to disk, never persisting the plaintext token when an encrypted copy exists."""
    to_disk = dict(data)
    if to_disk.get('auth_token_enc'):
        to_disk.pop('auth_token', None)
    with open(CONFIG_FILE, 'w') as f:
        json.dump(to_disk, f, indent=4)


def read_config():
    """Loads config, migrates plaintext tokens to DPAPI, and returns it with 'auth_token' decrypted in memory."""
    if not os.path.exists(CONFIG_FILE):
        return None
    try:
        with open(CONFIG_FILE, 'r') as f:
            data = json.load(f)
    except Exception as e:
        logging.error(f"Config file unreadable: {e}")
        return None

    changed = False

    if 'client_uuid' not in data:
        data['client_uuid'] = str(uuid.uuid4())
        changed = True

    # One-time migration: encrypt legacy plaintext tokens
    if data.get('auth_token') and not data.get('auth_token_enc'):
        try:
            data['auth_token_enc'] = protect_secret(data['auth_token'])
            changed = True
            logging.info("Migrated stored Plex token to encrypted storage.")
        except Exception as e:
            logging.warning(f"Could not encrypt stored token, keeping legacy format: {e}")

    token = None
    if data.get('auth_token_enc'):
        try:
            token = unprotect_secret(data['auth_token_enc'])
        except Exception as e:
            # Typically means the config was copied from another PC or Windows user
            logging.error(f"Could not decrypt stored token: {e}")
    if token is None:
        token = data.get('auth_token')

    if changed:
        write_config(data)

    data['auth_token'] = token  # In-memory only
    return data


# --- DYNAMIC TRAY ICON GENERATOR ---
def create_status_icon(base_icon_path, status_color):
    try:
        base = Image.open(base_icon_path).convert("RGBA")
        colors = {
            "green": (35, 165, 89, 255),  # Playing
            "blue": (88, 101, 242, 255),  # Paused
            "orange": (250, 166, 26, 255),  # Idle
            "red": (237, 66, 69, 255),  # Error
            "yellow": (254, 231, 92, 255),  # Warning
            "grey": (153, 170, 181, 255)  # Paused/Ghost Mode
        }
        color = colors.get(status_color, (128, 128, 128, 255))
        overlay = Image.new('RGBA', base.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        w, h = base.size
        dot_size = int(w * 0.35)
        x0, y0 = w - dot_size, h - dot_size
        draw.ellipse((x0, y0, w, h), fill=color, outline=(0, 0, 0, 255), width=2)
        return Image.alpha_composite(base, overlay)
    except Exception as e:
        logging.error(f"Icon Gen Error: {e}")
        return Image.open(base_icon_path)


class SetupWizard:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title(f"{APP_NAME} Setup")
        self.root.geometry("500x550")
        self.bg_color, self.fg_color, self.accent_color = "#1f1f1f", "#ffffff", "#e5a00d"
        self.root.configure(bg=self.bg_color)
        dark_title_bar(self.root)
        style = ttk.Style()
        style.theme_use('clam')
        style.configure("TFrame", background=self.bg_color)
        style.configure("TLabel", background=self.bg_color, foreground=self.fg_color, font=("Segoe UI", 10))
        style.configure("Header.TLabel", font=("Segoe UI", 16, "bold"), foreground=self.accent_color)
        style.configure("TButton", background="#333333", foreground="white", borderwidth=0)
        style.map("TButton", background=[('active', self.accent_color)])
        if os.path.exists(ICON_ICO): self.root.iconbitmap(ICON_ICO)
        self.account, self.servers, self.client_identifier = None, [], str(uuid.uuid4())
        self.build_ui()

    def build_ui(self):
        self.main_frame = ttk.Frame(self.root, padding=20)
        self.main_frame.pack(fill="both", expand=True)
        if os.path.exists(ICON_PNG):
            img = Image.open(ICON_PNG).resize((100, 100), Image.Resampling.LANCZOS)
            self.logo_img = ImageTk.PhotoImage(img)
            tk.Label(self.main_frame, image=self.logo_img, bg=self.bg_color).pack(pady=(0, 10))
        ttk.Label(self.main_frame, text=f"Welcome to {APP_NAME}", style="Header.TLabel").pack(pady=(0, 20))

        # Step 1: Initial Login Text
        self.status_lbl = ttk.Label(self.main_frame, text="Please sign in to your Plex account with the button below.",
                                    wraplength=450)
        self.status_lbl.pack(pady=10)

        self.content_frame = ttk.Frame(self.main_frame)
        self.content_frame.pack(fill="both", expand=True)
        self.login_btn = ttk.Button(self.content_frame, text="Sign in with Plex", command=self.start_oauth)
        self.login_btn.pack(pady=20)

    def start_oauth(self):
        self.login_btn.config(state="disabled")

        def oauth_thread():
            try:
                headers = {'X-Plex-Product': APP_NAME, 'X-Plex-Client-Identifier': self.client_identifier,
                           'Accept': 'application/json'}
                res = requests.post("https://plex.tv/api/v2/pins?strong=true", headers=headers).json()
                webbrowser.open(
                    f"https://app.plex.tv/auth#?clientID={self.client_identifier}&code={res['code']}&context%5Bdevice%5D%5Bproduct%5D={APP_NAME}")
                auth_token = None
                for _ in range(60):
                    time.sleep(2)
                    check = requests.get(f"https://plex.tv/api/v2/pins/{res['id']}", headers=headers).json()
                    if check.get('authToken'):
                        auth_token = check['authToken']
                        break
                if not auth_token: raise Exception("Timed out.")
                self.account = MyPlexAccount(token=auth_token)
                self.root.after(0, self.show_server_selection)
            except Exception as e:
                self.root.after(0, lambda msg=str(e): messagebox.showerror("Error", msg))
                self.root.after(0, lambda: self.login_btn.config(state="normal"))

        threading.Thread(target=oauth_thread, daemon=True).start()

    def show_server_selection(self):
        for w in self.content_frame.winfo_children(): w.destroy()

        def fetch_servers():
            self.servers = [r for r in self.account.resources() if r.product == 'Plex Media Server']
            self.root.after(0, self._render_server_list)

        threading.Thread(target=fetch_servers, daemon=True).start()

    def _render_server_list(self):
        # Step 2: Server Selection Text
        self.status_lbl.config(text="Please select server")

        self.server_var = tk.StringVar()
        self.server_combo = ttk.Combobox(self.content_frame, textvariable=self.server_var, state="readonly")
        self.server_combo['values'] = [s.name for s in self.servers]
        self.server_combo.current(0)
        self.server_combo.pack(fill="x", pady=5)
        ttk.Button(self.content_frame, text="Next", command=self.select_user).pack(pady=20)

    def select_user(self):
        self.selected_server = self.servers[self.server_combo.current()]
        for w in self.content_frame.winfo_children(): w.destroy()

        # Discovery tries every address Plex knows for the server; unreachable ones can take a while to time out
        self.status_lbl.config(text=f"Connecting to {self.selected_server.name}...\n"
                                    "This can take up to a minute, please wait.")

        def fetch_users():
            try:
                self.plex_instance = self.selected_server.connect()
                logging.info(f"Setup connected to {self.selected_server.name} via {self.plex_instance._baseurl}")
            except Exception as e:
                logging.error(f"Setup could not connect to {self.selected_server.name}: {e}")
                self.root.after(0, lambda: messagebox.showerror(
                    "Connection Failed",
                    f"Couldn't reach '{self.selected_server.name}'.\n\n"
                    "Make sure the server is online and that you own it or are a Home/managed user on it."))
                self.root.after(0, self._render_server_list)
                return
            try:
                self.users = self.plex_instance.myPlexAccount().users()
                self.users.insert(0, self.plex_instance.myPlexAccount())
            except:
                self.users = [self.plex_instance.myPlexAccount()]
            self.root.after(0, self._render_user_list)

        threading.Thread(target=fetch_users, daemon=True).start()

    def _render_user_list(self):
        # Step 3: User Selection Text
        self.status_lbl.config(text="Please select user")

        self.user_var = tk.StringVar()
        self.user_combo = ttk.Combobox(self.content_frame, textvariable=self.user_var, state="readonly")
        self.user_combo['values'] = [u.username for u in self.users]
        self.user_combo.current(0)
        self.user_combo.pack(fill="x", pady=5)
        ttk.Button(self.content_frame, text="Next", command=self.select_libraries).pack(pady=20)

    def select_libraries(self):
        self.selected_user = self.user_combo.get()
        # Keep the full user object so we can also store its display title for matching
        self.selected_user_obj = self.users[self.user_combo.current()]
        for w in self.content_frame.winfo_children(): w.destroy()

        # Step 4: Library Selection Text
        self.status_lbl.config(text="Please select audiobook libraries (Optional)")

        sections = self.plex_instance.library.sections()
        self.lib_vars = {}
        for section in sections:
            var = tk.BooleanVar(value='book' in section.title.lower())
            tk.Checkbutton(self.content_frame, text=section.title, variable=var, bg=self.bg_color, fg=self.fg_color,
                           selectcolor="#444444").pack(anchor="w")
            self.lib_vars[section.title] = var
        ttk.Button(self.content_frame, text="Finish Setup", command=self.save_config).pack(pady=20)

    def save_config(self):
        token = self.account.authenticationToken
        config_data = {
            "server_name": self.selected_server.name,
            "server_id": getattr(self.selected_server, 'clientIdentifier', None),
            "server_url": getattr(self.plex_instance, '_baseurl', None),
            "user_filter": self.selected_user,
            # Display name / friendly title — sessions sometimes report this instead of the username
            "user_title": getattr(self.selected_user_obj, 'title', None) or self.selected_user,
            "audiobook_libraries": [n for n, v in self.lib_vars.items() if v.get()],
            "client_uuid": self.client_identifier
        }
        try:
            config_data["auth_token_enc"] = protect_secret(token)
        except Exception as e:
            logging.warning(f"Token encryption unavailable, storing in legacy format: {e}")
            config_data["auth_token"] = token
        write_config(config_data)
        self.root.destroy()

    def run(self):
        self.root.mainloop()


class PlexPresence:
    def __init__(self, config):
        self.running, self.rpc, self.plex = True, None, None
        self.config = config
        self.api = ApiClient(API_URL, config.get('client_uuid', ''), VERSION)
        self.discord_client_id = None
        self.last_activity_log = None
        self.last_unmatched_log = None
        self.status_color = "orange"
        self.status_text = "Idle"
        self.tray_icon = None
        self.tray_ready = False            # set once the tray icon is visible (create_tray's on_ready)
        self.pending_on_ready = []         # UI work raised before that (startup config check), run once it is
        self.notify_lock = threading.Lock()
        self.last_tray_color = None
        self.paused = False  # Ghost Mode Flag

        # /v2/config: fetched at startup, then every config_ttl (or on "Check for Updates")
        self.config_backoff = CONFIG_BACKOFF_START
        self.next_config_fetch = 0
        self.config_lock = threading.Lock()
        self.config_write_lock = threading.Lock()  # tray, update card and main loop all change self.config

        # Self-update state (see updater.py)
        self.update_offer = None      # release dict when a newer version is available
        self.update_required = False  # below the server's min_version
        self.updating = False
        self.prompted_required = set()  # required-update versions already shown in this run

    # --- /v2/config: Discord id, updates, announcements ---
    def refresh_config(self, manual=False):
        """Fetches /v2/config. Returns True on success. Safe to call from any thread."""
        with self.config_lock:
            data = self.api.get_config()
            now = time.time()
            if data is None:
                retry = self.config_backoff if not self.discord_client_id else CONFIG_RETRY_WHEN_CONNECTED
                self.next_config_fetch = now + retry
                self.config_backoff = min(self.config_backoff * 2, CONFIG_BACKOFF_MAX)
                logging.warning(f"Could not get config from the API, retrying in {retry}s")
                return False

            self.config_backoff = CONFIG_BACKOFF_START
            self.next_config_fetch = now + ApiClient.config_ttl(data)
            if not self.discord_client_id and data.get('discord_client_id'):
                self.discord_client_id = str(data['discord_client_id'])

            update = data.get('update') or {}
            self.update_required = bool(update.get('required'))
            self.update_offer = updater.offered_release(update)
            if self.update_offer and not manual:
                self._maybe_prompt_update()
            self._show_announcement(data.get('announcement'))
            if self.tray_icon:
                self.tray_icon.update_menu()
            return True

    def when_tray_ready(self, fn):
        # The startup config check runs before the tray icon exists, so hold UI until it is visible
        with self.notify_lock:
            if not self.tray_ready:
                self.pending_on_ready.append(fn)
                return
        fn()

    def on_tray_ready(self):
        with self.notify_lock:
            self.tray_ready = True
            pending, self.pending_on_ready = self.pending_on_ready, []
        for fn in pending:
            try:
                fn()
            except Exception as e:
                logging.error(f"Deferred UI action failed: {e}")

    def notify(self, message, title=APP_NAME):
        self.when_tray_ready(lambda: self._show_notification(message, title))

    def _show_notification(self, message, title):
        try:
            if self.tray_icon:
                self.tray_icon.notify(message, title)
        except Exception as e:
            logging.warning(f"Notification failed: {e}")

    def _maybe_prompt_update(self):
        """Opens the update card on its own (startup / periodic check), respecting Skip and Later."""
        version = self.update_offer['version']
        if not updater.should_prompt(version, self.update_required, self.config, time.time()):
            return
        if self.update_required:
            if version in self.prompted_required:
                return
            self.prompted_required.add(version)
        self.when_tray_ready(self.show_update_card)

    def show_update_card(self):
        """The update card for the current offer (also from the tray menu, where Skip/Later don't apply)."""
        release = self.update_offer
        if not release:
            return
        update_dialog.UpdateCard(
            app_name=APP_NAME, icon_ico=ICON_ICO, icon_png=ICON_PNG, current_version=VERSION,
            release=release, required=self.update_required, can_self_update=updater.can_self_update(),
            actions=_UpdateActions(self), cancelled_error=updater.UpdateCancelled,
        ).show()

    def show_updated_card(self):
        update_dialog.UpdateCard(
            app_name=APP_NAME, icon_ico=ICON_ICO, icon_png=ICON_PNG, current_version=VERSION, updated_to=VERSION,
            notes_url=f"https://github.com/malvinarum/Plex-Rich-Presence/releases/tag/v{VERSION}",
        ).show()

    def _show_announcement(self, ann):
        if not isinstance(ann, dict) or not ann.get('id') or not ann.get('text'):
            return
        seen = self.config.get('seen_announcements', [])
        if ann['id'] in seen:
            return
        self.notify(str(ann['text'])[:250], "PlexRPC notice" if ann.get('level') != 'warning' else "PlexRPC warning")
        self.update_config(lambda c: c.__setitem__('seen_announcements', (c.get('seen_announcements', []) + [ann['id']])[-20:]))

    def update_config(self, change):
        """Applies change(config) and saves it, under one lock. Safe to call from any thread."""
        with self.config_write_lock:
            change(self.config)
            try:
                write_config(self.config)
            except Exception as e:
                logging.error(f"Failed to save config: {e}")

    def _try_saved_address(self):
        url = self.config.get('server_url')
        if not url:
            return False
        try:
            server = PlexServer(url, self.config['auth_token'], timeout=PLEX_DIRECT_TIMEOUT)
            expected_id = self.config.get('server_id')
            if expected_id and server.machineIdentifier != expected_id:
                logging.info(f"Saved address {url} is a different server now, rediscovering...")
                return False
            self.plex = server
            logging.info(f"Connected to Plex Server: {self.config['server_name']} via saved address {url}")
            return True
        except Exception as e:
            logging.info(f"Saved address {url} unreachable ({type(e).__name__}), rediscovering...")
            return False

    def connect_plex(self):
        try:
            logging.info("Connecting to Plex...")
            if self._try_saved_address():
                return True

            account = MyPlexAccount(token=self.config['auth_token'])
            resource = account.resource(self.config['server_name'])
            self.plex = resource.connect()
            logging.info(f"Connected to Plex Server: {self.config['server_name']} via {self.plex._baseurl}")

            # Remember what worked so the next launch skips discovery
            new_url = self.plex._baseurl
            new_id = getattr(resource, 'clientIdentifier', None)
            if new_url != self.config.get('server_url') or (new_id and new_id != self.config.get('server_id')):
                def remember(c):
                    c['server_url'] = new_url
                    if new_id:
                        c['server_id'] = new_id
                self.update_config(remember)
            return True
        except Exception as e:
            logging.error(f"Plex Connection Error: {e}")
            self.status_color = "red"
            self.status_text = "Plex Error"
            return False

    def connect_discord(self):
        try:
            # The Discord id comes from /v2/config, fetched (with backoff) by the update loop
            if self.discord_client_id:
                logging.info(f"Connecting to Discord RPC (ID: {self.discord_client_id})...")
                self.rpc = Presence(self.discord_client_id)
                self.rpc.connect()
                logging.info("Successfully connected to Discord RPC!")
        except Exception as e:
            logging.error(f"Discord RPC Error: {e}")
            self.status_color = "yellow"
            self.status_text = "Discord Disconnected"
            self.rpc = None

    # --- USER MATCHING ---
    def _target_names(self):
        names = {self.config.get('user_filter'), self.config.get('user_title')}
        return {n.lower() for n in names if n}

    @staticmethod
    def _session_names(session):
        return {u.lower() for u in (getattr(session, 'usernames', None) or []) if u}

    def _find_session(self, sessions):
        targets = self._target_names()
        for s in sessions:
            if targets & self._session_names(s):
                return s

        # Nothing matched — log what we saw (once per change) so identity issues are diagnosable
        if sessions:
            seen = tuple(sorted(
                f"{getattr(s, 'title', '?')} [{', '.join(getattr(s, 'usernames', None) or []) or 'no username'}]"
                for s in sessions))
            if seen != self.last_unmatched_log:
                logging.info(f"Active sessions found but none matched {sorted(targets)}: {list(seen)}")
                self.last_unmatched_log = seen
        else:
            self.last_unmatched_log = None
        return None

    def get_activity(self):
        try:
            sessions = self.plex.sessions()
            current = self._find_session(sessions)

            if not current:
                self.status_color = "orange"
                self.status_text = "Idle"
                return None

            current_activity_type = ActivityType.WATCHING

            status = {
                "details": current.title,
                "state": "Playing",
                "large_image": "plex_logo",
                "small_image": "playing_icon",
                "small_text": "Playing",
                "buttons": [{"label": "Get PlexRPC", "url": "https://github.com/malvinarum/Plex-Rich-Presence"}]
            }

            is_paused = current.players[0].state == 'paused' if hasattr(current,
                                                                        'players') and current.players else False

            if is_paused:
                self.status_color = "blue"
                self.status_text = "Paused"
            else:
                self.status_color = "green"
                self.status_text = "Playing"

            if not is_paused and hasattr(current, 'viewOffset') and hasattr(current, 'duration'):
                status['start'] = time.time() - (current.viewOffset / 1000)
                status['end'] = status['start'] + (current.duration / 1000)
            elif is_paused:
                status['state'], status['small_text'] = "Paused", "Paused"

            q, type_, album_name, artist = current.title, 'movie', None, None
            # Release year disambiguates same-titled films (e.g. "Unthinkable")
            year = getattr(current, 'year', None) if current.type == 'movie' else None

            if current.type == 'episode':
                q, type_ = current.grandparentTitle, 'tv'
                status['details'] = q
                status['state'] = f"S{current.parentIndex:02d}E{current.index:02d} - {current.title}" + (
                    " (Paused)" if is_paused else "")

            elif current.type == 'track':
                current_activity_type = ActivityType.LISTENING
                artist = current.originalTitle or current.grandparentTitle or "Unknown Artist"
                album = getattr(current, 'parentTitle', '')
                album_name = album  # Save this to pass to the API separately
                # Plain artist name (no "by") so it reads naturally in Discord's short status
                status['state'] = artist + (" (Paused)" if is_paused else "")
                status['large_text'] = album if album else artist

                section = current.librarySectionTitle or ''
                if section in self.config.get('audiobook_libraries', []) or 'book' in section.lower():
                    type_, status['large_image'] = 'book', "book_icon"
                else:
                    type_, status['large_image'] = 'music', "plex_logo"
                # v2 API: title in q, artist (author for books) and album as separate parameters
                q = current.title

            status['activity_type'] = current_activity_type

            # Show what's playing in Discord's short status instead of "Watching Plex":
            #   video -> title  ("Watching Unthinkable")   via details
            #   audio -> artist ("Listening to Disturbed") via state
            if StatusDisplayType is not None:
                if not self.config.get('show_title_in_status', True):
                    status['status_display_type'] = StatusDisplayType.NAME
                elif current.type == 'track':
                    status['status_display_type'] = StatusDisplayType.STATE
                else:
                    status['status_display_type'] = StatusDisplayType.DETAILS

            if q:
                match = self.api.get_metadata(
                    type_, q,
                    year=year if type_ == 'movie' else None,
                    artist=artist if type_ in ('music', 'book') else None,
                    album=album_name if type_ == 'music' else None,
                )

                if match:
                    status['large_image'] = match['image']
                    if not status.get('large_text') or status['large_text'] == artist:
                        # Fallback to the album the API found if Plex was missing it
                        status['large_text'] = match.get('album') or match.get('title') or q
                    url = match.get('url')
                    if isinstance(url, str) and url.startswith('https://'):
                        btn_label = "View on Deezer" if type_ == 'music' else "View Book" if type_ == 'book' else "View on TMDB"
                        status['buttons'].insert(0, {"label": btn_label, "url": url})
                        status['buttons'] = status['buttons'][:2]

            return status
        except Exception as e:
            logging.error(f"Activity Error: {e}")
            self.status_color = "red"
            self.status_text = "Logic Error"
            return None

    def update_tray_icon(self):
        """Updates the tray icon state directly from the main loop"""
        if not self.tray_icon: return
        base_icon = ICON_PNG if os.path.exists(ICON_PNG) else ICON_ICO
        try:
            current_title = f"{APP_NAME}: {self.status_text}"
            if self.updating:
                current_title = f"{APP_NAME}: Updating..."
            elif self.update_required:
                current_title += " (update required)"
            elif self.update_offer:
                current_title += f" (v{self.update_offer['version']} available)"
            if self.tray_icon.title != current_title:
                self.tray_icon.title = current_title

            if self.status_color != self.last_tray_color:
                new_icon = create_status_icon(base_icon, self.status_color)
                self.tray_icon.icon = new_icon
                self.last_tray_color = self.status_color
        except Exception as e:
            logging.error(f"Tray Update Error: {e}")

    def update_loop(self):
        logging.info("Starting update loop...")
        if StatusDisplayType is None:
            logging.warning("Installed pypresence has no StatusDisplayType; 'Show Title in Status' is unavailable. "
                            "Upgrade pypresence to enable it.")
        while self.running:
            # --- /v2/config: Discord id + update check, at startup and every config_ttl ---
            if time.time() >= self.next_config_fetch:
                self.refresh_config()
            # A 426 from /v2/metadata means the same as update.required in /v2/config
            if self.api.update_required is not None and not self.update_required:
                self.update_required = True
                if self.tray_icon:
                    self.tray_icon.update_menu()

            # --- CHECK GHOST MODE ---
            if self.paused:
                self.status_color = "grey"
                self.status_text = "Presence Paused"
                self.update_tray_icon()

                # Clear RPC if it was active
                if self.rpc:
                    try:
                        self.rpc.clear()
                    except:
                        pass

                time.sleep(2)  # Short sleep to respond quickly to toggle
                continue

            if not self.plex:
                self.status_color = "red"
                self.status_text = "Plex Disconnected"
                if not self.connect_plex():
                    self.update_tray_icon()
                    time.sleep(30);
                    continue

            if not self.rpc:
                self.status_color = "yellow"
                self.status_text = "Connecting Discord..."
                self.update_tray_icon()
                self.connect_discord()

            activity = self.get_activity()

            if activity and self.rpc:
                current_signature = (activity.get('details'), activity.get('state'))
                if current_signature != self.last_activity_log:
                    logging.info(f"Update: {activity.get('details')} - {activity.get('state')}")
                    self.last_activity_log = current_signature

                try:
                    self.rpc.update(**activity)
                except Exception as e:
                    logging.error(f"RPC Update Failed: {e}")
                    self.status_color = "yellow"
                    self.status_text = "Discord Disconnected"
                    self.rpc = None
            elif self.rpc:
                if self.last_activity_log is not None:
                    logging.info("Update: Session Ended (Idle)")
                    self.last_activity_log = None
                try:
                    self.rpc.clear()
                except:
                    pass

            self.update_tray_icon()
            time.sleep(15)

    def stop(self):
        self.running = False
        if self.rpc:
            try:
                self.rpc.clear()  # Force wipe the status immediately
            except:
                pass
            try:
                self.rpc.close()  # Then sever the connection
            except Exception:
                pass


class _UpdateActions(update_dialog.UpdateActions):
    """What the update card does in the app (update_dialog.py)."""

    def __init__(self, app):
        self.app = app

    def skip(self, version):
        logging.info(f"Update v{version}: skipped by the user")
        def change(c):
            c['update_skipped'] = version
            c.pop('update_later', None)
        self.app.update_config(change)

    def later(self, version):
        logging.info(f"Update v{version}: postponed by the user")
        until = time.time() + updater.REMIND_LATER_SECONDS
        self.app.update_config(lambda c: c.__setitem__('update_later', {'version': version, 'until': until}))

    def download(self, release, progress):
        _, new_path, _ = updater.paths(sys.executable)
        logging.info(f"Downloading update v{release['version']} from {release['url']}")
        try:
            updater.download(release, new_path, progress=progress)
        except updater.UpdateCancelled:
            logging.info("Update download cancelled by the user")
            raise
        except updater.UpdateError as e:
            logging.error(f"Update failed: {e}")
            raise
        logging.info("Update verified (size + SHA256), installing...")

    def install(self):
        exe, _, _ = updater.paths(sys.executable)
        # The new process waits for our single-instance mutex, so it can start before we exit.
        updater.swap_and_launch(exe)
        logging.info("Started the new version, exiting.")
        try:
            self.app.stop()
            if self.app.tray_icon:
                self.app.tray_icon.stop()
        finally:
            os._exit(0)

    def open_page(self, release):
        webbrowser.open(updater.release_page(release))

    def set_updating(self, busy):
        self.app.updating = busy
        self.app.update_tray_icon()
        if self.app.tray_icon:
            self.app.tray_icon.update_menu()


def create_tray(app):
    base_icon = ICON_PNG if os.path.exists(ICON_PNG) else ICON_ICO
    icon = pystray.Icon(APP_NAME, Image.open(base_icon), f"{APP_NAME} (Initializing...)")
    app.tray_icon = icon

    def on_quit(icon, item):
        icon.stop();
        app.stop();
        os._exit(0)

    # --- PAUSE TOGGLE ---
    def on_toggle_pause(icon, item):
        app.paused = not app.paused
        # Instantly clear presence the moment the button is clicked to prevent ghosting
        if app.paused and app.rpc:
            try:
                app.rpc.clear()
            except Exception as e:
                logging.error(f"Failed to clear RPC on pause: {e}")

    # --- SHOW TITLE IN STATUS TOGGLE ---
    def on_toggle_title_in_status(icon, item):
        app.update_config(lambda c: c.__setitem__('show_title_in_status', not c.get('show_title_in_status', True)))
        logging.info(f"Show title in status: {app.config['show_title_in_status']}")

    def on_reset(icon, item):
        def reset_thread():
            # Tkinter in a pystray background thread is a death sentence.
            # Using thread-safe native Windows API instead.
            MB_YESNO = 0x04
            MB_ICONWARNING = 0x30
            IDYES = 6

            result = ctypes.windll.user32.MessageBoxW(
                0,
                "This will delete your login configuration and exit the app. You will need to start it again manually.\n\nContinue?",
                "Reset Config",
                MB_YESNO | MB_ICONWARNING
            )

            if result == IDYES:
                logging.info("Resetting config...")
                if os.path.exists(CONFIG_FILE):
                    try:
                        os.remove(CONFIG_FILE)
                    except Exception as e:
                        logging.error(f"Failed to delete config: {e}")

                # Stop the app loops
                app.stop()
                icon.stop()

                # Force kill the process cleanly. os.execl is buggy on Windows.
                os._exit(0)

        threading.Thread(target=reset_thread, daemon=True).start()

    # --- UPDATES ---
    def on_install_update(icon, item):
        app.show_update_card()

    def on_check_updates(icon, item):
        def check_thread():
            if not app.refresh_config(manual=True):
                message_box("Couldn't reach the PlexRPC server to check for updates. Try again later.",
                            "Check for Updates", MB_ICONWARNING)
            elif app.update_offer:
                app.show_update_card()
            else:
                message_box(f"You're running the latest version (v{VERSION}).", "Check for Updates")

        threading.Thread(target=check_thread, daemon=True).start()

    def update_label(item):
        if app.update_offer:
            return f"Update to v{app.update_offer['version']}"
        return "Update required" if app.update_required else "Update"

    menu = pystray.Menu(
        pystray.MenuItem(f"{APP_NAME} v{VERSION}", None, enabled=False),
        pystray.MenuItem(update_label, on_install_update,
                         visible=lambda item: bool(app.update_offer), enabled=lambda item: not app.updating),
        pystray.MenuItem("Update required (download page)",
                         lambda i, v: webbrowser.open(updater.RELEASES_PAGE),
                         visible=lambda item: app.update_required and not app.update_offer),
        pystray.Menu.SEPARATOR,
        # Toggle Pause
        pystray.MenuItem("Pause Presence", on_toggle_pause, checked=lambda item: app.paused),
        # Toggle: "Watching Movie Title" vs "Watching Plex" in Discord's short status
        pystray.MenuItem("Show Title in Status", on_toggle_title_in_status,
                         checked=lambda item: app.config.get('show_title_in_status', True),
                         enabled=StatusDisplayType is not None),
        pystray.MenuItem("Run on Startup", lambda i, v: set_startup(not is_startup_enabled()),
                         checked=lambda i: is_startup_enabled()),
        pystray.MenuItem("Check for Updates", on_check_updates, enabled=lambda item: not app.updating),
        pystray.MenuItem("Reset Config", on_reset),
        pystray.MenuItem("Quit", on_quit)
    )

    icon.menu = menu

    def on_ready(icon):
        icon.visible = True
        app.on_tray_ready()
        if after_update:
            app.show_updated_card()

    icon.run(setup=on_ready)


if __name__ == "__main__":
    after_update = updater.AFTER_UPDATE_FLAG in sys.argv
    # Right after a self-update the previous process may still be shutting down.
    if not acquire_single_instance(wait_seconds=10 if after_update else 0):
        logging.info("Another PlexRPC instance is already running. Exiting.")
        ctypes.windll.user32.MessageBoxW(
            0,
            f"{APP_NAME} is already running.\n\nCheck your system tray (including the hidden icons area).",
            APP_NAME,
            0x40  # MB_ICONINFORMATION
        )
        sys.exit()

    if after_update:
        logging.info(f"Started after self-update, now v{VERSION}")
    # Leftover PlexRPC.old.exe / .new.exe from an update (no-op when running from source)
    threading.Thread(target=updater.cleanup_after_update, daemon=True).start()

    config = read_config()
    if not config or not config.get('auth_token'):
        if config:
            logging.warning("Stored credentials are unreadable on this PC/user. Re-running setup.")
        SetupWizard().run()
        config = read_config()
        if not config or not config.get('auth_token'): sys.exit()
    app = PlexPresence(config)
    threading.Thread(target=app.update_loop, daemon=True).start()
    create_tray(app)