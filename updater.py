"""One-click self-update for the PyInstaller onefile build (docs/API_v2.md §2.2, client rules).

Flow (only after an explicit user click):
  download PlexRPC.new.exe beside the exe -> verify size + SHA256 -> rename the running exe to
  PlexRPC.old.exe -> rename the new one to the original name (keeps the Run-on-Startup path valid)
  -> launch it with --after-update -> caller exits. Any failure rolls the renames back.
The new process deletes PlexRPC.old.exe on startup.
"""
import hashlib
import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

RELEASE_URL_PREFIX = "https://github.com/malvinarum/Plex-Rich-Presence/releases/download/"
RELEASES_PAGE = "https://github.com/malvinarum/Plex-Rich-Presence/releases/latest"
AFTER_UPDATE_FLAG = "--after-update"
DOWNLOAD_TIMEOUT = 30          # per socket read, not total
CHUNK = 256 * 1024

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


class UpdateError(Exception):
    """Shown to the user; the message must be readable."""


class UpdateCancelled(UpdateError):
    """Raised from a download progress callback to stop the download (the partial file is deleted)."""


REMIND_LATER_SECONDS = 3 * 24 * 3600   # "Later" in the update card asks again after this long


def should_prompt(version, required, prefs, now):
    """Whether to open the update card on its own (startup / periodic check) for `version`.

    `prefs` is the app config: `update_skipped` = version the user chose to skip,
    `update_later` = {"version": v, "until": epoch} from the "Later" button.
    A required update ignores both; a newer version than the skipped/postponed one is offered again.
    """
    if required:
        return True
    if prefs.get("update_skipped") == version:
        return False
    later = prefs.get("update_later")
    if isinstance(later, dict) and later.get("version") == version:
        until = later.get("until")
        if isinstance(until, (int, float)) and now < until:
            return False
    return True


def offered_release(update):
    """The release to offer from a /v2/config `update` object, or None if there is none or it fails the rules."""
    if not isinstance(update, dict) or not update.get("available"):
        return None
    release = update.get("release")
    if not isinstance(release, dict):
        return None
    url, sha, size, version = release.get("url"), release.get("sha256"), release.get("size"), release.get("version")
    if not (isinstance(url, str) and url.startswith(RELEASE_URL_PREFIX)):
        logging.warning(f"Ignoring update with an unexpected download URL: {url!r}")
        return None
    if not (isinstance(sha, str) and _SHA256_RE.match(sha)):
        return None
    if not (isinstance(size, int) and not isinstance(size, bool) and size > 0):
        return None
    if not (isinstance(version, str) and _VERSION_RE.match(version)):
        return None
    return release


def release_page(release):
    notes = (release or {}).get("notes_url")
    if isinstance(notes, str) and notes.startswith("https://github.com/malvinarum/Plex-Rich-Presence/"):
        return notes
    return RELEASES_PAGE


def paths(exe_path):
    exe = Path(exe_path)
    return exe, exe.with_name(f"{exe.stem}.new.exe"), exe.with_name(f"{exe.stem}.old.exe")


def can_self_update(exe_path=None):
    """True for the frozen exe in a folder we can write to (not e.g. Program Files)."""
    if not getattr(sys, "frozen", False) and exe_path is None:
        return False
    exe, _, _ = paths(exe_path or sys.executable)
    probe = exe.with_name(f".{exe.stem}-write-test")
    try:
        with open(probe, "wb"):
            pass
        probe.unlink()
        return True
    except OSError:
        return False


def download(release, dest, session=None, progress=None):
    """Downloads to `dest` and verifies size and SHA256. Deletes the file and raises UpdateError on any problem."""
    session = session or requests.Session()
    expected_size, expected_sha = release["size"], release["sha256"]
    digest, written = hashlib.sha256(), 0
    try:
        with session.get(release["url"], stream=True, timeout=DOWNLOAD_TIMEOUT) as r:
            r.raise_for_status()
            # GitHub redirects to its CDN; make sure we still ended up on https.
            if not r.url.startswith("https://"):
                raise UpdateError("The download was redirected to an insecure address.")
            with open(dest, "wb") as f:
                for chunk in r.iter_content(CHUNK):
                    written += len(chunk)
                    if written > expected_size:
                        raise UpdateError("The downloaded file is larger than expected.")
                    digest.update(chunk)
                    f.write(chunk)
                    if progress:
                        progress(written, expected_size)
    except UpdateError:
        _remove(dest)
        raise
    except (requests.RequestException, OSError) as e:
        _remove(dest)
        raise UpdateError(f"The download failed: {e}") from e

    if written != expected_size:
        _remove(dest)
        raise UpdateError(f"The download is incomplete ({written} of {expected_size} bytes).")
    if digest.hexdigest() != expected_sha:
        _remove(dest)
        raise UpdateError("The downloaded file failed the integrity check (SHA256 mismatch).")


def swap_and_launch(exe_path, launcher=None):
    """Replaces the running exe with the verified .new.exe and starts it. Rolls back on failure."""
    exe, new, old = paths(exe_path)
    launcher = launcher or _launch
    _remove(old)  # leftover from an earlier update

    os.replace(exe, old)              # Windows allows renaming a running exe
    try:
        os.replace(new, exe)
    except OSError as e:
        os.replace(old, exe)
        raise UpdateError(f"Could not put the new version in place: {e}") from e

    try:
        launcher(exe)
    except OSError as e:
        # Put everything back the way it was: new version aside, old one under its own name.
        os.replace(exe, new)
        os.replace(old, exe)
        _remove(new)
        raise UpdateError(f"Could not start the new version: {e}") from e


def _launch(exe):
    env = dict(os.environ)
    # Onefile: without this the child may reuse the parent's _MEI temp dir, which is deleted when we exit.
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([str(exe), AFTER_UPDATE_FLAG], env=env, close_fds=True, creationflags=flags,
                     cwd=str(Path(exe).parent))


def cleanup_after_update(exe_path=None, attempts=20, delay=0.5):
    """Deletes PlexRPC.old.exe / a stale .new.exe. The old process may still be exiting, so retry briefly."""
    if exe_path is None and not getattr(sys, "frozen", False):
        return
    _, new, old = paths(exe_path or sys.executable)
    _remove(new)
    for _ in range(attempts):
        if not old.exists() or _remove(old):
            return
        time.sleep(delay)
    logging.warning(f"Could not delete {old.name}; will try again next start.")


def _remove(path):
    try:
        Path(path).unlink(missing_ok=True)
        return True
    except OSError:
        return False
