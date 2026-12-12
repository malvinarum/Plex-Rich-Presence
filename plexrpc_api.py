"""Client for the PlexRPC API v2 (https://github.com/malvinarum/PlexRPC-API-v2, docs/API_v2.md).

Rules from the contract:
- branch on the `status` field, never on message text; ignore unknown fields
- cache metadata for exactly `cache_ttl` seconds (missing -> 60 s, 0 -> not at all); never forever
- the server decides about updates; the client only shows what /v2/config says
"""
import logging
import time
from collections import OrderedDict

import requests

DEFAULT_CACHE_TTL = 60          # contract: missing cache_ttl -> at most 60 s
MAX_CACHE_TTL = 24 * 60 * 60    # safety cap even if the server sends more
NETWORK_ERROR_TTL = 60          # no answer at all (timeout, DNS, bad JSON)
CACHE_MAX_ENTRIES = 500
METADATA_TIMEOUT = 5            # server aborts upstreams at 2.5 s
CONFIG_TIMEOUT = 10
DEFAULT_CONFIG_TTL = 6 * 60 * 60
MIN_CONFIG_TTL = 5 * 60


class ApiClient:
    def __init__(self, base_url, client_uuid, version, session=None, clock=time.time):
        self.base_url = base_url.rstrip("/")
        self.headers = {
            "X-Client-UUID": client_uuid,
            "X-App-Version": version,
            "User-Agent": f"PlexRPC/{version} (Windows)",
        }
        self.session = session or requests.Session()
        self.clock = clock
        self._cache = OrderedDict()   # key -> (expires_at, result)
        self._blocked_until = 0.0     # after 429: no metadata calls until then
        self.update_required = None   # update object from the last 426, cleared by a config refresh

    # --- /v2/config ---------------------------------------------------------------
    def get_config(self):
        """Returns the config dict (status 'ok'), or None if it could not be fetched."""
        try:
            r = self.session.get(f"{self.base_url}/v2/config", headers=self.headers, timeout=CONFIG_TIMEOUT)
            data = r.json()
        except (requests.RequestException, ValueError) as e:
            logging.warning(f"Config request failed: {e}")
            return None
        if not isinstance(data, dict) or data.get("status") != "ok":
            logging.warning(f"Config request returned HTTP {r.status_code}, status={_status(data)}")
            return None
        update = data.get("update") or {}
        # Config is the source of truth for updates: a fresh answer replaces an earlier 426.
        self.update_required = update if update.get("required") else None
        return data

    @staticmethod
    def config_ttl(config):
        try:
            ttl = int(config.get("config_ttl", DEFAULT_CONFIG_TTL))
        except (TypeError, ValueError):
            ttl = DEFAULT_CONFIG_TTL
        return max(ttl, MIN_CONFIG_TTL)

    # --- /v2/metadata -------------------------------------------------------------
    def get_metadata(self, type_, q, year=None, artist=None, album=None):
        """Returns the `match` dict, or None for no match / any error. Results are cached per cache_ttl."""
        params = {"type": type_, "q": q}
        if year:
            params["year"] = str(year)
        if artist:
            params["artist"] = artist
        if album:
            params["album"] = album
        key = tuple(sorted(params.items()))
        now = self.clock()

        hit = self._cache.get(key)
        if hit:
            if hit[0] > now:
                self._cache.move_to_end(key)
                return hit[1]
            del self._cache[key]

        if self.update_required is not None or now < self._blocked_until:
            return None

        match, ttl = self._fetch_metadata(params, now)
        if ttl > 0:
            self._cache[key] = (now + ttl, match)
            self._cache.move_to_end(key)
            while len(self._cache) > CACHE_MAX_ENTRIES:
                self._cache.popitem(last=False)
        return match

    def _fetch_metadata(self, params, now):
        """Returns (match_or_None, ttl_seconds)."""
        label = f"{params['type']}: {params['q']}"
        try:
            r = self.session.get(f"{self.base_url}/v2/metadata", params=params, headers=self.headers,
                                 timeout=METADATA_TIMEOUT)
            data = r.json()
            if not isinstance(data, dict):
                raise ValueError("response is not an object")
        except (requests.RequestException, ValueError) as e:
            logging.warning(f"Metadata lookup failed for {label} ({e})")
            return None, NETWORK_ERROR_TTL

        status = data.get("status")
        ttl = _ttl(data.get("cache_ttl"))

        if status == "ok":
            match = data.get("match")
            return (match if isinstance(match, dict) and match.get("image") else None), ttl
        if status == "not_found":
            return None, ttl
        if status == "update_required":
            self.update_required = data.get("update") or {"required": True}
            logging.warning("Metadata API says this version is no longer supported (update required).")
            return None, 0
        if status == "rate_limited":
            retry = _ttl(data.get("retry_after"), default=60)
            self._blocked_until = now + retry
            logging.warning(f"Metadata API rate limited, pausing lookups for {retry}s")
            return None, 0
        logging.warning(f"Metadata API returned HTTP {r.status_code}, status={status} for {label}")
        return None, ttl


def _ttl(value, default=DEFAULT_CACHE_TTL):
    try:
        ttl = int(value)
    except (TypeError, ValueError):
        return default
    return min(max(ttl, 0), MAX_CACHE_TTL)


def _status(data):
    return data.get("status") if isinstance(data, dict) else None
