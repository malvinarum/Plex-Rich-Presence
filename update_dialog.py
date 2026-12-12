"""The update card: a small PlexRPC window near the tray instead of a Windows notification or message box.

Views:  offer (Update now / Later / Skip this version)  ->  progress (download bar, Cancel)
        -> installing ("PlexRPC restarts")  |  error (Open download page / Close)
        updated (shown once after a self-update, closes by itself)

Each card runs its own Tk root on its own thread (pystray owns the main thread); every Tk call stays on that
thread. Work from other threads reaches the UI only through a queue polled with `after`.
"""
import ctypes
import ctypes.wintypes
import gc
import os
import queue
import threading
import tkinter as tk
import webbrowser
from tkinter import ttk

from PIL import Image, ImageTk

BG, FG, MUTED, ACCENT, BUTTON = "#1f1f1f", "#ffffff", "#a8a8a8", "#e5a00d", "#333333"
FONT = "Segoe UI"
WIDTH = 380
MARGIN = 16
UPDATED_AUTO_CLOSE_MS = 10_000

_open_lock = threading.Lock()
_open_card = None   # only one card at a time


def _work_area():
    """(left, top, right, bottom) of the desktop without the taskbar, or None."""
    try:
        rect = ctypes.wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
            return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        pass
    return None


def _dark_title_bar(window):
    try:
        window.update()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        value = ctypes.c_int(2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
    except Exception:
        pass


def _mb(size):
    return f"{size / (1024 * 1024):.1f} MB"


class UpdateActions:
    """What the card asks the app to do. main.py passes an instance with real implementations."""

    def skip(self, version): ...
    def later(self, version): ...
    def download(self, release, progress): ...      # blocks; raises updater.UpdateError; progress(done, total)
    def install(self): ...                           # swap + relaunch + exit the app; raises UpdateError
    def open_page(self, release): ...
    def set_updating(self, busy): ...


class UpdateCard:
    def __init__(self, *, app_name, icon_ico, icon_png, current_version, release=None, required=False,
                 can_self_update=True, actions=None, updated_to=None, notes_url=None, cancelled_error=Exception):
        self.app_name, self.icon_ico, self.icon_png = app_name, icon_ico, icon_png
        self.current_version, self.release, self.required = current_version, release, required
        self.can_self_update, self.actions = can_self_update, actions or UpdateActions()
        self.updated_to, self.notes_url = updated_to, notes_url
        self.cancelled_error = cancelled_error
        self.events = queue.Queue()
        self.cancel_requested = threading.Event()
        self.busy = False
        self.root = None

    # ---- lifecycle -------------------------------------------------------------------------------------------
    def show(self):
        """Opens the card on its own thread. Returns False if another card is already open."""
        global _open_card
        with _open_lock:
            if _open_card is not None:
                _open_card.events.put(("raise",))
                return False
            _open_card = self
        threading.Thread(target=self._run, daemon=True, name="UpdateCard").start()
        return True

    def _run(self):
        global _open_card
        try:
            self._build()
            self.root.mainloop()
        finally:
            self._release_tk()
            with _open_lock:
                _open_card = None

    def _release_tk(self):
        # Tk objects must be freed on the thread that created them, so drop every reference here.
        try:
            if self.root is not None:
                self.root.destroy()
        except tk.TclError:
            pass
        for name, value in list(vars(self).items()):
            if isinstance(value, (tk.Misc, tk.Image, ImageTk.PhotoImage)):
                setattr(self, name, None)
        self.root = None
        gc.collect()

    def _build(self):
        root = self.root = tk.Tk()
        root.withdraw()
        root.title(f"{self.app_name} Update")
        root.configure(bg=BG)
        root.resizable(False, False)
        root.attributes("-topmost", True)
        if self.icon_ico and os.path.exists(self.icon_ico):
            try:
                root.iconbitmap(self.icon_ico)
            except tk.TclError:
                pass
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Card.TFrame", background=BG)
        style.configure("Card.TLabel", background=BG, foreground=FG, font=(FONT, 10))
        style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=(FONT, 9))
        style.configure("Title.TLabel", background=BG, foreground=ACCENT, font=(FONT, 13, "bold"))
        style.configure("Link.TLabel", background=BG, foreground=ACCENT, font=(FONT, 9, "underline"))
        style.configure("SubtleLink.TLabel", background=BG, foreground=MUTED, font=(FONT, 9, "underline"))
        style.configure("TButton", background=BUTTON, foreground=FG, borderwidth=0, focusthickness=0,
                        padding=(14, 6), font=(FONT, 9))
        style.map("TButton", background=[("active", "#444444"), ("disabled", "#2a2a2a")],
                  foreground=[("disabled", "#777777")])
        style.configure("Primary.TButton", background=ACCENT, foreground="#1a1a1a", font=(FONT, 9, "bold"))
        style.map("Primary.TButton", background=[("active", "#f0b429"), ("disabled", "#6b5418")])
        style.configure("Card.Horizontal.TProgressbar", troughcolor="#2b2b2b", background=ACCENT,
                        bordercolor=BG, lightcolor=ACCENT, darkcolor=ACCENT)

        outer = ttk.Frame(root, style="Card.TFrame", padding=(18, 16, 18, 14))
        outer.pack(fill="both", expand=True)
        head = ttk.Frame(outer, style="Card.TFrame")
        head.pack(fill="x")
        if self.icon_png and os.path.exists(self.icon_png):
            img = Image.open(self.icon_png).resize((44, 44), Image.Resampling.LANCZOS)
            self._logo = ImageTk.PhotoImage(img, master=root)
            tk.Label(head, image=self._logo, bg=BG).pack(side="left", anchor="n", padx=(0, 12))
        self.text_box = ttk.Frame(head, style="Card.TFrame")
        self.text_box.pack(side="left", fill="x", expand=True)
        self.title_lbl = ttk.Label(self.text_box, style="Title.TLabel", wraplength=WIDTH - 110)
        self.title_lbl.pack(anchor="w")
        self.sub_lbl = ttk.Label(self.text_box, style="Muted.TLabel", wraplength=WIDTH - 110, justify="left")
        self.sub_lbl.pack(anchor="w", pady=(2, 0))
        self.extra = ttk.Frame(self.text_box, style="Card.TFrame")
        self.extra.pack(anchor="w", fill="x", pady=(6, 0))
        self.buttons = ttk.Frame(outer, style="Card.TFrame")
        self.buttons.pack(fill="x", pady=(14, 0))

        if self.updated_to:
            self._view_updated()
        else:
            self._view_offer()
        self._place()
        _dark_title_bar(root)
        root.deiconify()
        root.lift()
        root.after(100, self._poll)

    def _place(self):
        root = self.root
        root.update_idletasks()
        w, h = max(WIDTH, root.winfo_reqwidth()), root.winfo_reqheight()
        area = _work_area()
        if area:
            x, y = area[2] - w - MARGIN, area[3] - h - MARGIN - 32   # 32 ~ title bar height
        else:
            x, y = root.winfo_screenwidth() - w - MARGIN, root.winfo_screenheight() - h - 80
        root.geometry(f"{w}x{h}+{max(x, 0)}+{max(y, 0)}")

    def _refit(self):
        if self.root.winfo_ismapped():   # first layout is placed by _build
            self._place()

    def _close(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _on_close(self):
        if self.busy:            # downloading: closing the window means Cancel
            self._cancel()
            return
        if self.release and not self.updated_to and not self.required:
            self.actions.later(self.release["version"])
        self._close()

    # ---- views -----------------------------------------------------------------------------------------------
    def _reset(self):
        for frame in (self.extra, self.buttons):
            for child in frame.winfo_children():
                child.destroy()

    def _link(self, parent, text, command, style="Link.TLabel"):
        lbl = ttk.Label(parent, text=text, style=style, cursor="hand2")
        lbl.bind("<Button-1>", lambda e: command())
        return lbl

    def _view_offer(self):
        self._reset()
        r, v = self.release, self.release["version"]
        if self.required:
            self.title_lbl.config(text=f"Update {self.app_name} to {v}")
            self.sub_lbl.config(text=f"Version {self.current_version} is no longer supported. Album art and "
                                     f"posters stop showing until you update.")
        else:
            self.title_lbl.config(text=f"{self.app_name} {v} is available")
            self.sub_lbl.config(text=f"You have {self.current_version} · {_mb(r['size'])} download")
        if r.get("notes_url"):
            self._link(self.extra, "What's new ↗", lambda: webbrowser.open(r["notes_url"])).pack(anchor="w")

        if not self.required:
            self._link(self.buttons, "Skip this version", self._skip, "SubtleLink.TLabel").pack(side="left")
        if self.can_self_update:
            ttk.Button(self.buttons, text="Update now", style="Primary.TButton",
                       command=self._start_update).pack(side="right")
        else:
            ttk.Button(self.buttons, text="Download page", style="Primary.TButton",
                       command=self._open_page_and_close).pack(side="right")
        ttk.Button(self.buttons, text="Later", command=self._on_close).pack(side="right", padx=(0, 8))
        self.root.bind("<Return>", lambda e: self._start_update() if self.can_self_update
                       else self._open_page_and_close())
        self.root.bind("<Escape>", lambda e: self._on_close())
        self._refit()

    def _view_progress(self):
        self._reset()
        v = self.release["version"]
        self.title_lbl.config(text=f"Downloading {self.app_name} {v}…")
        self.sub_lbl.config(text="From GitHub; it is checked before it is installed.")
        self.bar = ttk.Progressbar(self.extra, style="Card.Horizontal.TProgressbar", mode="determinate",
                                   maximum=self.release["size"], length=WIDTH - 110)
        self.bar.pack(anchor="w", fill="x")
        self.progress_lbl = ttk.Label(self.extra, style="Muted.TLabel", text=f"0.0 / {_mb(self.release['size'])}")
        self.progress_lbl.pack(anchor="w", pady=(4, 0))
        self.cancel_btn = ttk.Button(self.buttons, text="Cancel", command=self._cancel)
        self.cancel_btn.pack(side="right")
        self.root.unbind("<Return>")
        self.root.bind("<Escape>", lambda e: self._cancel())
        self._refit()

    def _view_installing(self):
        self._reset()
        self.title_lbl.config(text=f"Installing {self.app_name} {self.release['version']}…")
        self.sub_lbl.config(text=f"{self.app_name} restarts in a moment.")
        self.root.unbind("<Escape>")
        self._refit()

    def _view_error(self, message):
        self._reset()
        self.title_lbl.config(text="The update didn't finish")
        self.sub_lbl.config(text=f"{message}\n\nNothing was changed; you're still on {self.current_version}.")
        ttk.Button(self.buttons, text="Download page", style="Primary.TButton",
                   command=self._open_page_and_close).pack(side="right")
        ttk.Button(self.buttons, text="Close", command=self._close).pack(side="right", padx=(0, 8))
        self.root.bind("<Escape>", lambda e: self._close())
        self._refit()

    def _view_updated(self):
        self._reset()
        self.title_lbl.config(text=f"{self.app_name} was updated to {self.updated_to}")
        self.sub_lbl.config(text="You're all set. Your Discord status keeps working as before.")
        if self.notes_url:
            self._link(self.extra, "What's new ↗", lambda: webbrowser.open(self.notes_url)).pack(anchor="w")
        ttk.Button(self.buttons, text="OK", style="Primary.TButton", command=self._close).pack(side="right")
        self.root.bind("<Return>", lambda e: self._close())
        self.root.bind("<Escape>", lambda e: self._close())
        self.root.after(UPDATED_AUTO_CLOSE_MS, self._close)

    # ---- actions ---------------------------------------------------------------------------------------------
    def _skip(self):
        self.actions.skip(self.release["version"])
        self._close()

    def _open_page_and_close(self):
        self.actions.open_page(self.release)
        self._close()

    def _cancel(self):
        self.cancel_requested.set()
        try:
            self.cancel_btn.config(state="disabled", text="Cancelling…")
        except (AttributeError, tk.TclError):
            pass

    def _start_update(self):
        if self.busy:
            return
        self.busy = True
        self.cancel_requested.clear()
        self.actions.set_updating(True)
        self._view_progress()
        threading.Thread(target=self._worker, daemon=True, name="UpdateDownload").start()

    def _worker(self):
        def progress(done, total):
            if self.cancel_requested.is_set():
                raise self.cancelled_error("Download cancelled.")
            self.events.put(("progress", done, total))

        try:
            self.actions.download(self.release, progress)
        except self.cancelled_error:
            self.events.put(("cancelled",))
            return
        except Exception as e:
            self.events.put(("error", str(e) or "The download failed."))
            return
        self.events.put(("installing",))
        try:
            self.actions.install()       # exits the process on success
        except Exception as e:
            self.events.put(("error", str(e) or "The update could not be installed."))

    def _poll(self):
        try:
            while True:
                event = self.events.get_nowait()
                kind = event[0]
                if kind == "progress":
                    _, done, total = event
                    self.bar.config(value=done)
                    self.progress_lbl.config(text=f"{_mb(done)} / {_mb(total)}")
                elif kind == "installing":
                    self._view_installing()
                elif kind == "cancelled":
                    self.busy = False
                    self.actions.set_updating(False)
                    self._view_offer()
                elif kind == "error":
                    self.busy = False
                    self.actions.set_updating(False)
                    self._view_error(event[1])
                elif kind == "raise":
                    self.root.deiconify()
                    self.root.lift()
                    self.root.focus_force()
        except queue.Empty:
            pass
        except tk.TclError:
            return
        self.root.after(100, self._poll)
