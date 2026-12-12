import requests

from plexrpc_api import ApiClient, CACHE_MAX_ENTRIES, MAX_CACHE_TTL

MATCH = {"title": "Heat", "artist": None, "album": None, "image": "https://image.tmdb.org/t/p/w500/h.jpg",
         "url": "https://www.themoviedb.org/movie/949", "source": "tmdb"}


class Resp:
    def __init__(self, body, status=200):
        self.body, self.status_code = body, status

    def json(self):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": params, "headers": headers})
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def client(*responses):
    clock = Clock()
    session = FakeSession(*responses)
    return ApiClient("https://api.example/", "uuid-1", "2.6.0", session=session, clock=clock), session, clock


def test_sends_headers_and_v2_params():
    api, session, _ = client(Resp({"status": "ok", "type": "music", "match": MATCH, "cache_ttl": 10}))
    api.get_metadata("music", "Song", artist="Artist", album="Album")
    call = session.calls[0]
    assert call["url"] == "https://api.example/v2/metadata"
    assert call["params"] == {"type": "music", "q": "Song", "artist": "Artist", "album": "Album"}
    assert call["headers"]["X-Client-UUID"] == "uuid-1"
    assert call["headers"]["X-App-Version"] == "2.6.0"


def test_caches_for_exactly_cache_ttl():
    api, session, clock = client(
        Resp({"status": "ok", "type": "movie", "match": MATCH, "cache_ttl": 100}),
        Resp({"status": "ok", "type": "movie", "match": MATCH, "cache_ttl": 100}),
    )
    assert api.get_metadata("movie", "Heat", year=1995) == MATCH
    clock.t += 99
    assert api.get_metadata("movie", "Heat", year=1995) == MATCH
    assert len(session.calls) == 1
    clock.t += 2
    api.get_metadata("movie", "Heat", year=1995)
    assert len(session.calls) == 2


def test_not_found_is_cached_and_returns_none():
    api, session, clock = client(Resp({"status": "not_found", "type": "movie", "cache_ttl": 3600}))
    assert api.get_metadata("movie", "Nothing") is None
    clock.t += 3599
    assert api.get_metadata("movie", "Nothing") is None
    assert len(session.calls) == 1


def test_missing_ttl_means_60s_and_zero_means_no_cache():
    api, session, clock = client(
        Resp({"status": "not_found", "type": "tv"}),
        Resp({"status": "not_found", "type": "tv"}),
        Resp({"status": "not_found", "type": "tv", "cache_ttl": 0}),
        Resp({"status": "not_found", "type": "tv", "cache_ttl": 0}),
    )
    api.get_metadata("tv", "A")
    clock.t += 59
    api.get_metadata("tv", "A")
    assert len(session.calls) == 1
    clock.t += 2
    api.get_metadata("tv", "A")
    assert len(session.calls) == 2
    clock.t += 61
    api.get_metadata("tv", "A")
    api.get_metadata("tv", "A")
    assert len(session.calls) == 4


def test_never_caches_forever():
    api, _, _ = client(Resp({"status": "ok", "type": "movie", "match": MATCH, "cache_ttl": 10 ** 9}))
    api.get_metadata("movie", "Heat")
    (expires, _), = api._cache.values()
    assert expires == 1000.0 + MAX_CACHE_TTL


def test_upstream_error_returns_none_with_server_ttl():
    api, session, clock = client(Resp({"status": "upstream_error", "type": "music", "cache_ttl": 300}, 502))
    assert api.get_metadata("music", "Song") is None
    clock.t += 299
    api.get_metadata("music", "Song")
    assert len(session.calls) == 1


def test_network_error_and_bad_json_are_cached_briefly():
    api, session, clock = client(requests.ConnectionError("down"), Resp(ValueError("not json"), 500))
    assert api.get_metadata("book", "Dune") is None
    clock.t += 59
    assert api.get_metadata("book", "Dune") is None
    assert len(session.calls) == 1
    clock.t += 2
    assert api.get_metadata("book", "Dune") is None
    assert len(session.calls) == 2


def test_rate_limited_pauses_all_lookups_for_retry_after():
    api, session, clock = client(
        Resp({"status": "rate_limited", "retry_after": 30, "cache_ttl": 30}, 429),
        Resp({"status": "ok", "type": "movie", "match": MATCH, "cache_ttl": 10}),
    )
    assert api.get_metadata("movie", "A") is None
    assert api.get_metadata("movie", "B") is None  # different title, still paused
    assert len(session.calls) == 1
    clock.t += 31
    assert api.get_metadata("movie", "B") == MATCH


def test_update_required_stops_lookups_until_config_clears_it():
    update = {"required": True, "available": True, "latest_version": "2.7.0"}
    api, session, _ = client(
        Resp({"status": "update_required", "update": update, "cache_ttl": 0}, 426),
        Resp({"status": "ok", "discord_client_id": "1", "config_ttl": 21600,
              "update": {"required": False, "available": False}}),
        Resp({"status": "ok", "type": "movie", "match": MATCH, "cache_ttl": 10}),
    )
    assert api.get_metadata("movie", "A") is None
    assert api.update_required == update
    assert api.get_metadata("movie", "A") is None
    assert len(session.calls) == 1
    assert api.get_config()["status"] == "ok"
    assert api.update_required is None
    assert api.get_metadata("movie", "A") == MATCH


def test_ok_without_image_counts_as_no_match():
    api, _, _ = client(Resp({"status": "ok", "type": "movie", "match": {"title": "x"}, "cache_ttl": 10}))
    assert api.get_metadata("movie", "x") is None


def test_cache_is_bounded():
    responses = [Resp({"status": "not_found", "type": "movie", "cache_ttl": 600}) for _ in range(CACHE_MAX_ENTRIES + 5)]
    api, _, _ = client(*responses)
    for i in range(CACHE_MAX_ENTRIES + 5):
        api.get_metadata("movie", f"T{i}")
    assert len(api._cache) == CACHE_MAX_ENTRIES


def test_cache_evicts_least_recently_used_first():
    n = CACHE_MAX_ENTRIES + 1
    responses = [Resp({"status": "not_found", "type": "movie", "cache_ttl": 600}) for _ in range(n)]
    api, session, _ = client(*responses)
    for i in range(CACHE_MAX_ENTRIES):
        api.get_metadata("movie", f"T{i}")
    api.get_metadata("movie", "T0")          # cache hit: T0 becomes the most recently used
    assert len(session.calls) == CACHE_MAX_ENTRIES
    api.get_metadata("movie", "New")         # one over the limit: evicts T1, not T0
    cached = [set(dict(key).values()) for key in api._cache]
    assert len(cached) == CACHE_MAX_ENTRIES
    assert any("T0" in values for values in cached)
    assert not any("T1" in values for values in cached)


def test_get_config_failures_return_none():
    api, _, _ = client(
        requests.Timeout("slow"),
        Resp({"status": "internal_error", "message": "x", "cache_ttl": 60}, 500),
        Resp({"status": "bad_request"}, 400),
    )
    assert api.get_config() is None
    assert api.get_config() is None
    assert api.get_config() is None


def test_config_ttl_has_a_floor_and_default():
    assert ApiClient.config_ttl({"config_ttl": 21600}) == 21600
    assert ApiClient.config_ttl({"config_ttl": 1}) == 300
    assert ApiClient.config_ttl({}) == 21600
    assert ApiClient.config_ttl({"config_ttl": "junk"}) == 21600
