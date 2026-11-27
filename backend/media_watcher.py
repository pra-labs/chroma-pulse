"""Universal macOS Now Playing watcher using the compiled `nowplaying` CLI bridge."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable, Optional

logger = logging.getLogger(__name__)

_DEFAULT_REPO_BIN = Path(__file__).resolve().parent.parent / "ble-bridge" / "nowplaying"
_LOCAL_BIN = Path.home() / ".local" / "bin" / "nowplaying"


def resolve_nowplaying_bin() -> str:
    """Resolve the `nowplaying` CLI path from env, ~/.local/bin, or repo ble-bridge."""
    env_path = os.environ.get("NOWPLAYING_BIN_PATH", "").strip()
    if env_path:
        return env_path
    if _LOCAL_BIN.exists():
        return str(_LOCAL_BIN)
    return str(_DEFAULT_REPO_BIN)


NOWPLAYING_BIN = resolve_nowplaying_bin()


def make_track_hash(
    title: Optional[str],
    artist: Optional[str],
    album: Optional[str],
) -> Optional[str]:
    """Compute a stable cache key hash from (title, artist, album)."""
    if not title or not title.strip():
        return None
    raw = f"{title.strip()}|{(artist or '').strip()}|{(album or '').strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


@dataclass(frozen=True)
class TrackInfo:
    """Snapshot of the current system Now Playing state and track metadata."""

    id: Optional[str] = None
    app_name: Optional[str] = None
    name: Optional[str] = None
    artist: Optional[str] = None
    album: Optional[str] = None
    artwork_url: Optional[str] = None
    artwork_data: Optional[bytes] = field(default=None, repr=False, compare=False)
    player_state: str = "stopped"
    duration_ms: int = 0
    position_ms: int = 0
    updated_at: int = 0

    def to_dict(self) -> dict:
        """Return a JSON-serializable dictionary representation (without raw artwork bytes)."""
        return {
            "id": self.id,
            "app_name": self.app_name,
            "name": self.name,
            "artist": self.artist,
            "album": self.album,
            "artwork_url": self.artwork_url,
            "player_state": self.player_state,
            "duration_ms": self.duration_ms,
            "position_ms": self.position_ms,
            "updated_at": self.updated_at,
        }


def parse_nowplaying_json(raw: str, updated_at: Optional[int] = None) -> TrackInfo:
    """Parse JSON stdout from the `nowplaying` Swift CLI into a TrackInfo object."""
    ts = updated_at if updated_at is not None else int(time.time() * 1000)
    text = raw.strip()
    if not text:
        return TrackInfo(player_state="stopped", updated_at=ts)

    data = json.loads(text)
    player_state = str(data.get("player_state") or "stopped").lower()
    if player_state not in {"playing", "paused", "stopped"}:
        player_state = "stopped"

    title = data.get("title")
    title = str(title).strip() if isinstance(title, str) and title.strip() else None
    artist = data.get("artist")
    artist = str(artist).strip() if isinstance(artist, str) and artist.strip() else None
    album = data.get("album")
    album = str(album).strip() if isinstance(album, str) and album.strip() else None
    app_name = data.get("app_name")
    app_name = str(app_name).strip() if isinstance(app_name, str) and app_name.strip() else None
    artwork_url = data.get("artwork_url")
    artwork_url = str(artwork_url).strip() if isinstance(artwork_url, str) and artwork_url.strip() else None

    artwork_bytes: Optional[bytes] = None
    art_b64 = data.get("artwork_data")
    if isinstance(art_b64, str) and art_b64:
        try:
            artwork_bytes = base64.b64decode(art_b64)
        except Exception:
            artwork_bytes = None

    duration_ms = max(0, int(data.get("duration_ms") or 0))
    position_ms = max(0, int(data.get("position_ms") or 0))
    out_ts = int(data.get("updated_at") or ts)

    if player_state == "stopped" or not title:
        return TrackInfo(
            app_name=app_name,
            player_state="stopped",
            updated_at=out_ts,
        )

    track_hash = make_track_hash(title, artist, album)
    return TrackInfo(
        id=track_hash,
        app_name=app_name,
        name=title,
        artist=artist,
        album=album,
        artwork_url=artwork_url,
        artwork_data=artwork_bytes,
        player_state=player_state,
        duration_ms=duration_ms,
        position_ms=position_ms,
        updated_at=out_ts,
    )


class MediaWatcher:
    """Polls macOS system Now Playing via `nowplaying` (0.5s playing, 1.0s idle)."""

    def __init__(
        self,
        on_change: Callable[[TrackInfo], Awaitable[None]],
        poll_interval: float = 1.0,
        bin_path: Optional[str] = None,
    ) -> None:
        self._on_change = on_change
        self._poll_interval = poll_interval
        self._bin_path = bin_path or resolve_nowplaying_bin()
        self._task: Optional[asyncio.Task[None]] = None
        self._stop_event = asyncio.Event()
        self._last_track: Optional[TrackInfo] = None
        self._last_error_msg: Optional[str] = None

    @staticmethod
    def _state_key(info: TrackInfo) -> tuple:
        """Return comparable tuple of track metadata/state excluding updated_at."""
        return (
            info.id,
            info.app_name,
            info.name,
            info.artist,
            info.album,
            info.artwork_url,
            len(info.artwork_data) if info.artwork_data else 0,
            info.player_state,
            info.duration_ms,
            info.position_ms,
        )

    @property
    def current_track(self) -> TrackInfo:
        """Return the most recently observed TrackInfo."""
        return self._last_track or TrackInfo()

    async def start(self) -> None:
        """Start the background polling loop."""
        if self._task and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._poll_loop(), name="media-watcher")

    async def stop(self) -> None:
        """Stop the background polling loop."""
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _query_nowplaying(self) -> Optional[TrackInfo]:
        """Run `nowplaying` in an async subprocess and parse JSON output."""
        proc = await asyncio.create_subprocess_exec(
            self._bin_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=3.0)
        if proc.returncode != 0:
            err = stderr.decode("utf-8", errors="replace").strip()
            if err != self._last_error_msg:
                logger.warning("nowplaying error: %s", err or f"exit {proc.returncode}")
                self._last_error_msg = err
            return None

        self._last_error_msg = None
        return parse_nowplaying_json(stdout.decode("utf-8", errors="replace"))

    async def _poll_loop(self) -> None:
        """Continuously poll system Now Playing, emitting on changes or every 0.5s while playing."""
        while not self._stop_event.is_set():
            info: Optional[TrackInfo] = None
            try:
                info = await self._query_nowplaying()
                if info is not None:
                    prev = self._last_track
                    state_changed = prev is None or self._state_key(info) != self._state_key(prev)
                    is_playing = info.player_state == "playing"

                    if state_changed or is_playing:
                        prev_state = prev.player_state if prev else None
                        prev_track_identity = (prev.id, prev.name, prev.artist) if prev else None
                        curr_track_identity = (info.id, info.name, info.artist)
                        self._last_track = info

                        if info.player_state != prev_state:
                            logger.info("Media state (%s): %s", info.app_name or "system", info.player_state)
                        if info.name and is_playing and (
                            curr_track_identity != prev_track_identity or prev_state != "playing"
                        ):
                            logger.info(
                                "Now playing [%s]: %s - %s",
                                info.app_name or "Media",
                                info.artist or "Unknown",
                                info.name,
                            )

                        await self._on_change(info)
            except asyncio.TimeoutError:
                if self._last_error_msg != "timeout":
                    logger.warning("nowplaying query timed out")
                    self._last_error_msg = "timeout"
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                msg = str(exc)
                if msg != self._last_error_msg:
                    logger.warning("Media watcher error: %s", msg)
                    self._last_error_msg = msg

            interval = 0.5 if (info is not None and info.player_state == "playing") else self._poll_interval
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass


async def control_media(action: str, position_sec: Optional[float] = None) -> bool:
    """Send a transport command (playpause, next, previous, seek) via `nowplaying`."""
    bin_path = resolve_nowplaying_bin()
    if action == "seek":
        if position_sec is None:
            return False
        cmd = [bin_path, "seek", f"{max(0.0, float(position_sec)):.3f}"]
    elif action in {"playpause", "next", "previous"}:
        cmd = [bin_path, action]
    else:
        logger.warning("Unknown media control action: %s", action)
        return False

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=3.0)
    except (asyncio.TimeoutError, OSError) as exc:
        logger.warning("Media control '%s' failed: %s", action, exc)
        return False

    if proc.returncode != 0:
        err = stderr.decode("utf-8", errors="replace").strip()
        logger.warning("Media control '%s' error: %s", action, err or f"exit {proc.returncode}")
        return False
    return True


async def poll_media() -> Optional[TrackInfo]:
    """Run a one-shot `nowplaying` poll and return TrackInfo or None."""
    bin_path = resolve_nowplaying_bin()
    try:
        proc = await asyncio.create_subprocess_exec(
            bin_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=3.0)
    except (asyncio.TimeoutError, OSError) as exc:
        logger.warning("Media poll failed: %s", exc)
        return None

    if proc.returncode != 0:
        err = stderr.decode("utf-8", errors="replace").strip()
        logger.warning("nowplaying error: %s", err or f"exit {proc.returncode}")
        return None

    try:
        return parse_nowplaying_json(stdout.decode("utf-8", errors="replace"))
    except Exception as exc:
        logger.warning("Failed to parse nowplaying JSON: %s", exc)
        return None
