"""LRCLIB lyrics fetching, LRC parsing, and memory/disk caching."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

_env_cache_dir = os.environ.get("CHROMA_CACHE_DIR", "").strip()
CACHE_DIR = (
    Path(_env_cache_dir) / "lyrics"
    if _env_cache_dir
    else Path(__file__).resolve().parent / ".cache" / "lyrics"
)
USER_AGENT = "chroma-pulse/1.0 (https://github.com/pra-labs/chroma-pulse)"
LRCLIB_GET_URL = "https://lrclib.net/api/get"
LRCLIB_SEARCH_URL = "https://lrclib.net/api/search"
REQUEST_TIMEOUT_SEC = 6.0

_TIMESTAMP_RE = re.compile(r"\[(\d+):(\d{2})(?:\.(\d{1,3}))?\]")
_WORD_TIMESTAMP_RE = re.compile(r"<(\d+):(\d{2})(?:\.(\d{1,3}))?>")

MAX_LINE_GAP_MS = 8000
FINAL_LINE_DURATION_MS = 4000


def _parse_time_ms(minutes: str, seconds: str, frac: Optional[str]) -> int:
    millis = int(frac.ljust(3, "0")) if frac else 0
    return (int(minutes) * 60 + int(seconds)) * 1000 + millis


def _estimate_words(text: str, start_ms: int, end_ms: int) -> list[dict[str, Any]]:
    """Estimate per-word start_ms and end_ms proportional to character length."""
    raw_words = text.split()
    if not raw_words:
        return []

    weights = [max(1, len(word)) for word in raw_words]
    total_weight = sum(weights)
    duration = max(0, end_ms - start_ms)
    cum_weight = 0
    words: list[dict[str, Any]] = []

    for idx, word in enumerate(raw_words):
        w_start = start_ms + round(duration * cum_weight / total_weight)
        cum_weight += weights[idx]
        if idx == len(raw_words) - 1:
            w_end = max(w_start, end_ms)
        else:
            w_end = max(w_start, start_ms + round(duration * cum_weight / total_weight))
        words.append({"word": word, "start_ms": w_start, "end_ms": w_end})

    return words


def _parse_inline_words(
    raw_body: str,
    line_time_ms: int,
) -> tuple[str, list[dict[str, Any]], Optional[int]]:
    """Parse Enhanced LRC inline <mm:ss.xx> word timestamps."""
    word_matches = list(_WORD_TIMESTAMP_RE.finditer(raw_body))
    segments: list[tuple[int, str]] = []
    explicit_end_ms: Optional[int] = None

    prefix = raw_body[: word_matches[0].start()].strip()
    if prefix:
        segments.append((line_time_ms, prefix))

    for idx, match in enumerate(word_matches):
        seg_ts = _parse_time_ms(match.group(1), match.group(2), match.group(3))
        seg_end_idx = (
            word_matches[idx + 1].start()
            if idx + 1 < len(word_matches)
            else len(raw_body)
        )
        seg_text = raw_body[match.end() : seg_end_idx].strip()
        if seg_text:
            segments.append((seg_ts, seg_text))
        elif idx == len(word_matches) - 1:
            explicit_end_ms = seg_ts

    if not segments:
        return "", [], explicit_end_ms

    words: list[dict[str, Any]] = []
    for idx, (seg_start, seg_text) in enumerate(segments):
        seg_words = seg_text.split()
        if idx < len(segments) - 1:
            next_seg_start: Optional[int] = max(seg_start, segments[idx + 1][0])
        elif explicit_end_ms is not None:
            next_seg_start = max(seg_start, explicit_end_ms)
        else:
            next_seg_start = None

        if len(seg_words) == 1:
            words.append(
                {"word": seg_words[0], "start_ms": seg_start, "end_ms": next_seg_start}
            )
        elif next_seg_start is not None:
            words.extend(_estimate_words(seg_text, seg_start, next_seg_start))
        else:
            for word in seg_words:
                words.append({"word": word, "start_ms": seg_start, "end_ms": None})

    clean_text = " ".join(w["word"] for w in words)
    return clean_text, words, explicit_end_ms


def _compute_line_end_ms(
    time_ms: int,
    next_time_ms: Optional[int],
    explicit_end_ms: Optional[int] = None,
) -> int:
    if explicit_end_ms is not None:
        return max(time_ms, explicit_end_ms)
    if next_time_ms is not None:
        return max(time_ms, min(next_time_ms, time_ms + MAX_LINE_GAP_MS))
    return time_ms + FINAL_LINE_DURATION_MS


def _enrich_synced_lines(lines: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """Ensure every synced line has end_ms and per-word timing."""
    needs_enrichment = any(
        not isinstance(line, dict)
        or not isinstance(line.get("end_ms"), int)
        or not isinstance(line.get("words"), list)
        for line in lines
    )
    if not needs_enrichment:
        return lines, False

    valid_lines = [
        dict(line)
        for line in lines
        if isinstance(line, dict) and isinstance(line.get("time_ms"), int)
    ]
    valid_lines.sort(key=lambda entry: entry["time_ms"])

    enriched: list[dict[str, Any]] = []
    for idx, line in enumerate(valid_lines):
        time_ms = line["time_ms"]
        text = str(line.get("text", "")).strip()
        next_time_ms = (
            valid_lines[idx + 1]["time_ms"] if idx + 1 < len(valid_lines) else None
        )
        end_ms = line.get("end_ms")
        if not isinstance(end_ms, int):
            end_ms = _compute_line_end_ms(time_ms, next_time_ms)

        words = line.get("words")
        if not isinstance(words, list):
            words = _estimate_words(text, time_ms, end_ms)

        enriched.append(
            {
                "time_ms": time_ms,
                "end_ms": end_ms,
                "text": text,
                "words": words,
            }
        )

    return enriched, True


def parse_lrc(lrc_text: str) -> list[dict[str, Any]]:
    """Parse LRC/Enhanced LRC text into sorted lines with end_ms and word timings."""
    if not lrc_text:
        return []

    raw_entries: list[tuple[int, str, Optional[list[dict[str, Any]]], Optional[int]]] = []
    for raw_line in lrc_text.splitlines():
        matches = list(_TIMESTAMP_RE.finditer(raw_line))
        if not matches:
            continue

        raw_body = _TIMESTAMP_RE.sub("", raw_line).strip()
        if not raw_body:
            continue

        has_inline_words = bool(_WORD_TIMESTAMP_RE.search(raw_body))

        for match in matches:
            time_ms = _parse_time_ms(match.group(1), match.group(2), match.group(3))
            if has_inline_words:
                clean_text, words, explicit_end_ms = _parse_inline_words(
                    raw_body, time_ms
                )
                if not clean_text:
                    continue
                raw_entries.append((time_ms, clean_text, words, explicit_end_ms))
            else:
                raw_entries.append((time_ms, raw_body, None, None))

    raw_entries.sort(key=lambda entry: entry[0])

    parsed: list[dict[str, Any]] = []
    for idx, (time_ms, text, words, explicit_end_ms) in enumerate(raw_entries):
        next_time_ms = (
            raw_entries[idx + 1][0] if idx + 1 < len(raw_entries) else None
        )
        end_ms = _compute_line_end_ms(time_ms, next_time_ms, explicit_end_ms)

        if words is None:
            final_words = _estimate_words(text, time_ms, end_ms)
        else:
            # Finalize any trailing words that lacked a following <mm:ss.xx> tag
            pending_idx = next(
                (i for i, w in enumerate(words) if w["end_ms"] is None), None
            )
            if pending_idx is not None:
                tail_start = words[pending_idx]["start_ms"]
                end_ms = max(end_ms, tail_start)
                tail_text = " ".join(w["word"] for w in words[pending_idx:])
                final_words = words[:pending_idx] + _estimate_words(
                    tail_text, tail_start, end_ms
                )
            else:
                if words:
                    end_ms = max(end_ms, words[-1]["end_ms"])
                final_words = words

        parsed.append(
            {
                "time_ms": time_ms,
                "end_ms": end_ms,
                "text": text,
                "words": final_words,
            }
        )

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
                if data.get("synced") or data.get("status") == "synced":
                    enriched_lines, changed = _enrich_synced_lines(data["lines"])
                    if changed:
                        data["lines"] = enriched_lines
                        self._write_disk_cache(track_id, data)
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
