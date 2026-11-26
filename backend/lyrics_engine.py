"""LRCLIB lyrics fetching, LRC parsing, and memory/disk caching."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

CACHE_DIR = Path(__file__).resolve().parent / ".cache" / "lyrics"
USER_AGENT = "spotify-melk-sync/1.0 (https://github.com/pra-labs)"
LRCLIB_GET_URL = "https://lrclib.net/api/get"
LRCLIB_SEARCH_URL = "https://lrclib.net/api/search"
REQUEST_TIMEOUT_SEC = 6.0

_TIMESTAMP_RE = re.compile(r"\[(\d+):(\d{2})(?:\.(\d{1,3}))?\]")


def parse_lrc(lrc_text: str) -> list[dict[str, Any]]:
    """Parse LRC text into sorted [{'time_ms': int, 'text': str}] entries."""
    if not lrc_text:
        return []

    parsed: list[dict[str, Any]] = []
    for raw_line in lrc_text.splitlines():
        matches = list(_TIMESTAMP_RE.finditer(raw_line))
        if not matches:
            continue

        lyric_text = _TIMESTAMP_RE.sub("", raw_line).strip()
        if not lyric_text:
            continue

        for match in matches:
            minutes = int(match.group(1))
            seconds = int(match.group(2))
            frac = match.group(3)
            millis = int(frac.ljust(3, "0")) if frac else 0
            time_ms = (minutes * 60 + seconds) * 1000 + millis
            parsed.append({"time_ms": time_ms, "text": lyric_text})

    parsed.sort(key=lambda entry: entry["time_ms"])
    return parsed


def _safe_cache_key(track_id: str) -> str:
    """Convert a Spotify track ID into a filesystem-safe filename stem."""
    cleaned = re.sub(r"[^a-zA-Z0-9._-]", "_", track_id.strip())
    if not cleaned:
        return hashlib.sha256(track_id.encode("utf-8")).hexdigest()[:24]
    return cleaned


def _not_found_payload() -> dict[str, Any]:
    return {"synced": False, "status": "not_found", "lines": []}


def _record_to_payload(record: dict[str, Any]) -> dict[str, Any]:
    """Convert an LRCLIB JSON record into our normalized lyrics payload."""
    if record.get("instrumental"):
        return {"synced": False, "status": "instrumental", "lines": []}

    synced_raw = record.get("syncedLyrics")
    if isinstance(synced_raw, str) and synced_raw.strip():
        lines = parse_lrc(synced_raw)
        if lines:
            return {"synced": True, "status": "synced", "lines": lines}

    plain_raw = record.get("plainLyrics")
    if isinstance(plain_raw, str) and plain_raw.strip():
        lines = [
            {"time_ms": None, "text": line.strip()}
            for line in plain_raw.splitlines()
            if line.strip()
        ]
        if lines:
            return {"synced": False, "status": "unsynced", "lines": lines}

    return _not_found_payload()


def _pick_best_search_match(
    candidates: list[dict[str, Any]],
    target_duration_sec: int,
) -> Optional[dict[str, Any]]:
    """Select the best LRCLIB search candidate (preferring syncedLyrics & closest duration)."""
    usable = [
        item
        for item in candidates
        if isinstance(item, dict)
        and (
            item.get("instrumental")
            or (isinstance(item.get("syncedLyrics"), str) and item["syncedLyrics"].strip())
            or (isinstance(item.get("plainLyrics"), str) and item["plainLyrics"].strip())
        )
    ]
    if not usable:
        return None

    def score(item: dict[str, Any]) -> tuple[int, int, float]:
        has_synced = 0 if (isinstance(item.get("syncedLyrics"), str) and item["syncedLyrics"].strip()) else 1
        has_plain = 0 if (isinstance(item.get("plainLyrics"), str) and item["plainLyrics"].strip()) else 1
        item_dur = item.get("duration")
        if isinstance(item_dur, (int, float)) and target_duration_sec > 0:
            dur_diff = abs(float(item_dur) - float(target_duration_sec))
        else:
            dur_diff = 999999.0
        return (has_synced, has_plain, dur_diff)

    return min(usable, key=score)


class LyricsEngine:
    """Fetches synced/unsynced lyrics from LRCLIB with memory and disk caching."""

    def __init__(self, cache_dir: Optional[Path] = None) -> None:
        self._cache_dir = cache_dir or CACHE_DIR
        self._memory_cache: dict[str, dict[str, Any]] = {}

    def _cache_path(self, track_id: str) -> Path:
        return self._cache_dir / f"{_safe_cache_key(track_id)}.json"

    def _read_disk_cache(self, track_id: str) -> Optional[dict[str, Any]]:
        path = self._cache_path(track_id)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if (
                isinstance(data, dict)
                and isinstance(data.get("synced"), bool)
                and data.get("status") in {"synced", "unsynced", "instrumental", "not_found"}
                and isinstance(data.get("lines"), list)
            ):
                return data
        except Exception as exc:
            logger.debug("Failed to read lyrics cache %s: %s", path, exc)
        return None

    def _write_disk_cache(self, track_id: str, payload: dict[str, Any]) -> None:
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            path = self._cache_path(track_id)
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except Exception as exc:
            logger.warning("Failed to write lyrics cache for %s: %s", track_id, exc)

    def _http_get_json(self, base_url: str, params: dict[str, Any]) -> tuple[int, Any]:
        """Perform a synchronous HTTP GET to LRCLIB and return (status_code, parsed_json)."""
        query = urllib.parse.urlencode(
            {k: v for k, v in params.items() if v is not None and v != ""}
        )
        url = f"{base_url}?{query}"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SEC) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return resp.status, json.loads(raw)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return 404, None
            logger.warning("LRCLIB HTTP %s for %s", exc.code, base_url)
            return exc.code, None
        except Exception as exc:
            logger.warning("LRCLIB request failed (%s): %s", base_url, exc)
            return 0, None

    def _fetch_sync(
        self,
        track_name: str,
        artist_name: str,
        album_name: str,
        duration_ms: int,
    ) -> dict[str, Any]:
        """Fetch lyrics synchronously from LRCLIB (/api/get then /api/search fallback)."""
        duration_sec = round(duration_ms / 1000) if duration_ms > 0 else 0

        get_params: dict[str, Any] = {
            "track_name": track_name,
            "artist_name": artist_name,
        }
        if album_name:
            get_params["album_name"] = album_name
        if duration_sec > 0:
            get_params["duration"] = duration_sec

        status, data = self._http_get_json(LRCLIB_GET_URL, get_params)
        if status == 200 and isinstance(data, dict):
            payload = _record_to_payload(data)
            if payload["status"] != "not_found":
                return payload

        search_params: dict[str, Any] = {
            "track_name": track_name,
            "artist_name": artist_name,
        }
        s_status, s_data = self._http_get_json(LRCLIB_SEARCH_URL, search_params)
        if s_status == 200 and isinstance(s_data, list):
            best = _pick_best_search_match(s_data, duration_sec)
            if best is not None:
                return _record_to_payload(best)

        return _not_found_payload()

    async def get_lyrics(
        self,
        track_id: str,
        track_name: str,
        artist_name: str,
        album_name: str,
        duration_ms: int,
    ) -> dict[str, Any]:
        """Fetch normalized lyrics for a track, using memory and disk caches."""
        if not track_id or track_id.startswith("spotify:ad:"):
            return _not_found_payload()

        if track_id in self._memory_cache:
            return self._memory_cache[track_id]

        disk_cached = self._read_disk_cache(track_id)
        if disk_cached is not None:
            self._memory_cache[track_id] = disk_cached
            return disk_cached

        if not track_name or not artist_name:
            payload = _not_found_payload()
            self._memory_cache[track_id] = payload
            return payload

        payload = await asyncio.to_thread(
            self._fetch_sync,
            track_name,
            artist_name,
            album_name or "",
            duration_ms,
        )
        self._memory_cache[track_id] = payload
        if payload["status"] in {"synced", "unsynced", "instrumental"}:
            self._write_disk_cache(track_id, payload)
        return payload
