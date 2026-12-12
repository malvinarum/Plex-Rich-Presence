import sys
from types import SimpleNamespace

import pytest

import discord_ipc


def fake_scandir(*names):
    return lambda path: [SimpleNamespace(name=n) for n in names]


def test_picks_lowest_discord_pipe_without_opening_it():
    scandir = fake_scandir("mojo.123", "discord-ipc-1", "discord-ipc-0", "other")
    assert discord_ipc.find_discord_pipe(scandir=scandir) == r"\\?\pipe\discord-ipc-0"


def test_specific_pipe_number():
    scandir = fake_scandir("discord-ipc-0", "discord-ipc-1")
    assert discord_ipc.find_discord_pipe(1, scandir=scandir) == r"\\?\pipe\discord-ipc-1"
    assert discord_ipc.find_discord_pipe(5, scandir=scandir) is None


def test_no_discord_or_unreadable_pipe_dir():
    assert discord_ipc.find_discord_pipe(scandir=fake_scandir("mojo.1")) is None

    def broken(_):
        raise OSError("no access")

    assert discord_ipc.find_discord_pipe(scandir=broken) is None


@pytest.mark.skipif(sys.platform != "win32", reason="patch only applies on Windows")
def test_patch_replaces_lookup_in_both_modules():
    import pypresence
    import pypresence.baseclient
    import pypresence.utils

    assert pypresence.__version__ == "4.6.2", "patch targets 4.6.2; re-check discord_ipc.py before upgrading"
    assert discord_ipc.apply_patch() is True
    assert pypresence.utils.get_ipc_path is discord_ipc.find_discord_pipe
    assert pypresence.baseclient.get_ipc_path is discord_ipc.find_discord_pipe
