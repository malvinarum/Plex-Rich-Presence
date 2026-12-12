import hashlib
from pathlib import Path

import pytest
import requests

import updater

PAYLOAD = b"MZ" + b"\x00" * 5000 + b"new version"
RELEASE = {
    "version": "2.6.1",
    "url": "https://github.com/malvinarum/Plex-Rich-Presence/releases/download/v2.6.1/PlexRPC.exe",
    "sha256": hashlib.sha256(PAYLOAD).hexdigest(),
    "size": len(PAYLOAD),
    "notes_url": "https://github.com/malvinarum/Plex-Rich-Presence/releases/tag/v2.6.1",
    "published_at": "2026-12-20T18:00:00Z",
}


# --- offered_release -----------------------------------------------------------------
def test_offers_a_valid_release():
    assert updater.offered_release({"available": True, "release": RELEASE}) == RELEASE


@pytest.mark.parametrize("change", [
    {"url": "https://evil.example/PlexRPC.exe"},
    {"url": "http://github.com/malvinarum/Plex-Rich-Presence/releases/download/v2.6.1/PlexRPC.exe"},
    {"url": "https://github.com/someone-else/Plex-Rich-Presence/releases/download/v2.6.1/PlexRPC.exe"},
    {"sha256": "ABC"},
    {"sha256": RELEASE["sha256"].upper()},
    {"size": 0},
    {"size": "123"},
    {"size": True},
    {"version": "2.6"},
])
def test_rejects_releases_that_break_the_rules(change):
    assert updater.offered_release({"available": True, "release": {**RELEASE, **change}}) is None


def test_nothing_offered_when_not_available():
    assert updater.offered_release({"available": False, "release": RELEASE}) is None
    assert updater.offered_release(None) is None


def test_release_page_only_trusts_own_repo():
    assert updater.release_page(RELEASE) == RELEASE["notes_url"]
    assert updater.release_page({"notes_url": "https://evil.example"}) == updater.RELEASES_PAGE


# --- download --------------------------------------------------------------------------
class DownloadResp:
    def __init__(self, data, url=RELEASE["url"], status=200):
        self.data, self.url, self.status = data, url, status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError(f"HTTP {self.status}")

    def iter_content(self, size):
        for i in range(0, len(self.data), 1000):
            yield self.data[i:i + 1000]


class DownloadSession:
    def __init__(self, resp):
        self.resp = resp

    def get(self, url, stream=False, timeout=None):
        assert stream
        return self.resp


def test_download_verifies_and_keeps_file(tmp_path):
    dest = tmp_path / "PlexRPC.new.exe"
    updater.download(RELEASE, dest, session=DownloadSession(DownloadResp(PAYLOAD)))
    assert dest.read_bytes() == PAYLOAD


@pytest.mark.parametrize("data, message", [
    (PAYLOAD[:-1] + b"X", "SHA256"),
    (PAYLOAD[:-10], "incomplete"),
    (PAYLOAD + b"extra", "larger"),
])
def test_download_rejects_bad_files_and_deletes_them(tmp_path, data, message):
    dest = tmp_path / "PlexRPC.new.exe"
    with pytest.raises(updater.UpdateError, match=message):
        updater.download(RELEASE, dest, session=DownloadSession(DownloadResp(data)))
    assert not dest.exists()


def test_download_rejects_http_redirect_and_http_errors(tmp_path):
    dest = tmp_path / "PlexRPC.new.exe"
    with pytest.raises(updater.UpdateError, match="insecure"):
        updater.download(RELEASE, dest, session=DownloadSession(DownloadResp(PAYLOAD, url="http://x/PlexRPC.exe")))
    with pytest.raises(updater.UpdateError, match="download failed"):
        updater.download(RELEASE, dest, session=DownloadSession(DownloadResp(b"", status=404)))
    assert not dest.exists()


# --- swap_and_launch / cleanup ----------------------------------------------------------
def make_install(tmp_path):
    exe = tmp_path / "PlexRPC.exe"
    exe.write_bytes(b"old version")
    (tmp_path / "PlexRPC.new.exe").write_bytes(PAYLOAD)
    return exe


def test_swap_puts_new_version_under_original_name_and_launches_it(tmp_path):
    exe = make_install(tmp_path)
    launched = []
    updater.swap_and_launch(exe, launcher=launched.append)
    assert exe.read_bytes() == PAYLOAD
    assert (tmp_path / "PlexRPC.old.exe").read_bytes() == b"old version"
    assert not (tmp_path / "PlexRPC.new.exe").exists()
    assert launched == [exe]


def test_swap_rolls_back_when_launch_fails(tmp_path):
    exe = make_install(tmp_path)

    def fail(_):
        raise OSError("blocked by antivirus")

    with pytest.raises(updater.UpdateError, match="start the new version"):
        updater.swap_and_launch(exe, launcher=fail)
    assert exe.read_bytes() == b"old version"
    assert not (tmp_path / "PlexRPC.old.exe").exists()
    assert not (tmp_path / "PlexRPC.new.exe").exists()


def test_swap_rolls_back_when_new_file_is_missing(tmp_path):
    exe = make_install(tmp_path)
    (tmp_path / "PlexRPC.new.exe").unlink()
    with pytest.raises(updater.UpdateError, match="put the new version in place"):
        updater.swap_and_launch(exe, launcher=lambda _: None)
    assert exe.read_bytes() == b"old version"


def test_cleanup_removes_old_and_stale_new(tmp_path):
    exe = tmp_path / "PlexRPC.exe"
    exe.write_bytes(b"current")
    (tmp_path / "PlexRPC.old.exe").write_bytes(b"old")
    (tmp_path / "PlexRPC.new.exe").write_bytes(b"partial")
    updater.cleanup_after_update(exe, attempts=1, delay=0)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["PlexRPC.exe"]


def test_cleanup_retries_while_old_exe_is_still_locked(tmp_path, monkeypatch):
    exe = tmp_path / "PlexRPC.exe"
    exe.write_bytes(b"current")
    old = tmp_path / "PlexRPC.old.exe"
    old.write_bytes(b"old")
    real_unlink, tries = Path.unlink, []

    def unlink(self, missing_ok=False):
        if self == old:
            tries.append(1)
            if len(tries) < 3:  # the previous process is still exiting
                raise PermissionError("in use")
        return real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    updater.cleanup_after_update(exe, attempts=5, delay=0)
    assert len(tries) == 3
    assert not old.exists()


def test_cleanup_gives_up_after_its_attempts(tmp_path, monkeypatch):
    exe = tmp_path / "PlexRPC.exe"
    exe.write_bytes(b"current")
    old = tmp_path / "PlexRPC.old.exe"
    old.write_bytes(b"old")
    monkeypatch.setattr(updater, "_remove", lambda p: not Path(p).exists())
    updater.cleanup_after_update(exe, attempts=3, delay=0)  # must not raise
    assert old.exists()


def test_can_self_update_needs_a_writable_folder(tmp_path):
    assert updater.can_self_update(tmp_path / "PlexRPC.exe") is True
    assert list(tmp_path.iterdir()) == []  # probe file cleaned up


def test_download_can_be_cancelled_from_progress_and_deletes_file(tmp_path):
    dest = tmp_path / "PlexRPC.new.exe"
    seen = []

    def progress(done, total):
        seen.append(done)
        if done >= 2000:
            raise updater.UpdateCancelled("Download cancelled.")

    with pytest.raises(updater.UpdateCancelled):
        updater.download(RELEASE, dest, session=DownloadSession(DownloadResp(PAYLOAD)), progress=progress)
    assert not dest.exists()
    assert seen == [1000, 2000]


# --- should_prompt (update card opening on its own) -------------------------------------
NOW = 1_800_000_000


def test_prompt_for_a_new_version():
    assert updater.should_prompt("2.6.1", False, {}, NOW)


def test_skipped_version_is_not_prompted_but_a_newer_one_is():
    prefs = {"update_skipped": "2.6.1"}
    assert not updater.should_prompt("2.6.1", False, prefs, NOW)
    assert updater.should_prompt("2.6.2", False, prefs, NOW)


def test_later_waits_until_the_reminder_time_for_that_version_only():
    prefs = {"update_later": {"version": "2.6.1", "until": NOW + 60}}
    assert not updater.should_prompt("2.6.1", False, prefs, NOW)
    assert updater.should_prompt("2.6.1", False, prefs, NOW + 61)
    assert updater.should_prompt("2.6.2", False, prefs, NOW)


def test_required_update_ignores_skip_and_later():
    prefs = {"update_skipped": "2.6.1", "update_later": {"version": "2.6.1", "until": NOW + 60}}
    assert updater.should_prompt("2.6.1", True, prefs, NOW)


def test_malformed_later_pref_is_ignored():
    assert updater.should_prompt("2.6.1", False, {"update_later": "soon"}, NOW)
    assert updater.should_prompt("2.6.1", False, {"update_later": {"version": "2.6.1", "until": "x"}}, NOW)
