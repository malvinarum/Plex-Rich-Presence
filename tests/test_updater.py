import hashlib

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


def test_can_self_update_needs_a_writable_folder(tmp_path):
    assert updater.can_self_update(tmp_path / "PlexRPC.exe") is True
    assert list(tmp_path.iterdir()) == []  # probe file cleaned up
