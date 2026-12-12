"""Discord IPC pipe discovery fix for Windows (Discord "Phoenix" client).

pypresence 4.6.2 finds the pipe with utils.get_ipc_path(), which on Windows also *opens* every
\\\\?\\pipe\\discord-ipc-* entry as a test (utils.test_ipc_path). Phoenix serves a single pipe
instance, so that test open either fails with "All pipe instances are busy" (WinError 231) or
uses up the instance, and pypresence raises DiscordNotFound before it ever connects.

The fix: on Windows, pick the pipe by name only and let the real connection report errors.
baseclient imports get_ipc_path by name, so both modules must be patched.
Ref: kennethsible/jellyfin-rpc#50 / #53. Pinned to pypresence==4.6.2 (requirements.txt).
"""
import os
import sys

PIPE_DIR = r"\\?\pipe"


def find_discord_pipe(pipe=None, scandir=os.scandir):
    """Returns the first Discord IPC pipe path (lowest number), or None. Never opens the pipe."""
    prefix = "discord-ipc-" + ("" if pipe is None else str(pipe))
    try:
        names = sorted(e.name for e in scandir(PIPE_DIR) if e.name.startswith(prefix))
    except OSError:
        return None
    return rf"{PIPE_DIR}\{names[0]}" if names else None


def apply_patch():
    """Patches pypresence's pipe lookup on Windows. Returns True if the patch was applied."""
    if sys.platform != "win32":
        return False
    import pypresence.baseclient as _baseclient
    import pypresence.utils as _utils

    _utils.get_ipc_path = find_discord_pipe
    _baseclient.get_ipc_path = find_discord_pipe
    return True
