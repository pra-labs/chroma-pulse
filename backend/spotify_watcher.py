"""macOS Spotify Desktop watcher using osascript."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional

logger = logging.getLogger(__name__)

_FIELD_SEP = "\x1f"

_APPLESCRIPT = f"""
tell application "System Events"
    set spotifyRunning to (name of processes) contains "Spotify"
end tell
if not spotifyRunning then
    return "not_running"
end if
tell application "Spotify"
    set pState to (player state as string)
    if pState is "stopped" then
        return "stopped"
    end if
    set tId to ""
    set tName to ""
    set tArtist to ""
    set tAlbum to ""
    set tArt to ""
    set tDuration to ""
    set pPos to ""
    try
        set tId to (id of current track as string)
    end try
    try
        set tName to (name of current track as string)
    end try
    try
        set tArtist to (artist of current track as string)
    end try
    try
        set tAlbum to (album of current track as string)
    end try
    try
        set tArt to (artwork url of current track as string)
    end try
    try
        set tDuration to (duration of current track as string)
    end try
    try
        set pPos to (player position as string)
    end try
    return pState & "{_FIELD_SEP}" & tId & "{_FIELD_SEP}" & tName & "{_FIELD_SEP}" & tArtist & "{_FIELD_SEP}" & tAlbum & "{_FIELD_SEP}" & tArt & "{_FIELD_SEP}" & tDuration & "{_FIELD_SEP}" & pPos
end tell
""".strip()


@dataclass(frozen=True)
class TrackInfo:
    """Snapshot of the current Spotify playback state and track metadata."""

    id: Optional[str] = None
    name: Optional[str] = None
    artist: Optional[str] = None
    album: Optional[str] = None
    artwork_url: Optional[str] = None
    player_state: str = "not_running"
    duration_ms: int = 0
    position_ms: int = 0
    updated_at: int = 0

    def to_dict(self) -> dict:
        """Return a JSON-serializable dictionary representation."""
        return {
            "id": self.id,
            "name": self.name,
            "artist": self.artist,
            "album": self.album,
            "artwork_url": self.artwork_url,
            "player_state": self.player_state,
            "duration_ms": self.duration_ms,
            "position_ms": self.position_ms,
            "updated_at": self.updated_at,
        }


def _clean_field(value: str) -> Optional[str]:
    """Normalize AppleScript empty or missing values to None."""
    cleaned = value.strip()
    if not cleaned or cleaned == "missing value":
        return None
    return cleaned


def _parse_numeric_ms(value: str, scale: float = 1.0) -> int:
    """Parse a numeric AppleScript field into non-negative integer milliseconds."""
    cleaned = _clean_field(value)
    if cleaned is None:
        return 0
    try:
        parsed = float(cleaned.replace(",", "."))
    except ValueError:
        return 0
    if parsed <= 0:
        return 0
    return int(round(parsed * scale))


def parse_osascript_output(raw: str, updated_at: Optional[int] = None) -> TrackInfo:
    """Parse raw osascript output into a TrackInfo object."""
    ts = updated_at if updated_at is not None else int(time.time() * 1000)
    text = raw.strip()
    if not text or text == "not_running":
        return TrackInfo(player_state="not_running", updated_at=ts)
    if text == "stopped":
        return TrackInfo(player_state="stopped", updated_at=ts)

    parts = text.split(_FIELD_SEP)
    if len(parts) < 8:
        parts.extend([""] * (8 - len(parts)))

    player_state = _clean_field(parts[0]) or "stopped"
    track_id = _clean_field(parts[1])
    name = _clean_field(parts[2])
    artist = _clean_field(parts[3])
    album = _clean_field(parts[4])
    artwork_url = _clean_field(parts[5])
    duration_ms = _parse_numeric_ms(parts[6], scale=1.0)
    position_ms = _parse_numeric_ms(parts[7], scale=1000.0)

    # Ignore Spotify ads or incomplete track metadata without crashing.
    if track_id and track_id.startswith("spotify:ad:"):
        return TrackInfo(
            id=track_id,
            name="Advertisement",
            artist=None,
            album=None,
            artwork_url=None,
            player_state=player_state,
            duration_ms=duration_ms,
            position_ms=position_ms,
            updated_at=ts,
        )

    return TrackInfo(
        id=track_id,
        name=name,
        artist=artist,
        album=album,
        artwork_url=artwork_url,
        player_state=player_state,
        duration_ms=duration_ms,
        position_ms=position_ms,
        updated_at=ts,
    )


class SpotifyWatcher:
    """Polls local macOS Spotify Desktop app via osascript (0.5s playing, 1.0s idle)."""

    def __init__(
        self,
        on_change: Callable[[TrackInfo], Awaitable[None]],
        poll_interval: float = 1.0,
    ) -> None:
        self._on_change = on_change
        self._poll_interval = poll_interval
        self._task: Optional[asyncio.Task[None]] = None
        self._stop_event = asyncio.Event()
        self._last_track: Optional[TrackInfo] = None
        self._last_error_msg: Optional[str] = None

    @staticmethod
    def _state_key(info: TrackInfo) -> tuple:
        """Return comparable tuple of track metadata/state excluding updated_at."""
        return (
            info.id,
            info.name,
            info.artist,
            info.album,
            info.artwork_url,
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
        self._task = asyncio.create_task(self._poll_loop(), name="spotify-watcher")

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

    async def _query_spotify(self) -> Optional[TrackInfo]:
        """Run osascript in an async subprocess and parse the result."""
        proc = await asyncio.create_subprocess_exec(
            "osascript",
            "-e",
            _APPLESCRIPT,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=3.0)
        if proc.returncode != 0:
            err = stderr.decode("utf-8", errors="replace").strip()
            if err != self._last_error_msg:
                logger.warning("osascript error: %s", err or f"exit {proc.returncode}")
                self._last_error_msg = err
            return None

        self._last_error_msg = None
        return parse_osascript_output(stdout.decode("utf-8", errors="replace"))

    async def _poll_loop(self) -> None:
        """Continuously poll Spotify, emitting on changes or every 0.5s while playing."""
        while not self._stop_event.is_set():
            info: Optional[TrackInfo] = None
            try:
                info = await self._query_spotify()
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
                            logger.info("Spotify state: %s", info.player_state)
                        if info.name and is_playing and (
                            curr_track_identity != prev_track_identity or prev_state != "playing"
                        ):
                            logger.info("Now playing: %s - %s", info.artist or "Unknown", info.name)

                        await self._on_change(info)
            except asyncio.TimeoutError:
                if self._last_error_msg != "timeout":
                    logger.warning("osascript query timed out")
                    self._last_error_msg = "timeout"
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                msg = str(exc)
                if msg != self._last_error_msg:
                    logger.warning("Spotify watcher error: %s", msg)
                    self._last_error_msg = msg

            interval = 0.5 if (info is not None and info.player_state == "playing") else self._poll_interval
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass


_SPOTIFY_ACTIONS = {
    "playpause": 'tell application "Spotify" to playpause',
    "next": 'tell application "Spotify" to next track',
    "previous": 'tell application "Spotify" to previous track',
}


async def control_spotify(action: str) -> bool:
    """Send a playback control command to the macOS Spotify Desktop app."""
    script = _SPOTIFY_ACTIONS.get(action)
    if script is None:
        logger.warning("Unknown Spotify control action: %s", action)
        return False
    try:
        proc = await asyncio.create_subprocess_exec(
            "osascript",
            "-e",
            script,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=3.0)
    except (asyncio.TimeoutError, OSError) as exc:
        logger.warning("Spotify control '%s' failed: %s", action, exc)
        return False

    if proc.returncode != 0:
        err = stderr.decode("utf-8", errors="replace").strip()
        logger.warning("Spotify control '%s' error: %s", action, err or f"exit {proc.returncode}")
        return False
    return True


async def poll_spotify() -> Optional[TrackInfo]:
    """Run a one-shot osascript poll of Spotify and return TrackInfo or None."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "osascript",
            "-e",
            _APPLESCRIPT,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=3.0)
    except (asyncio.TimeoutError, OSError) as exc:
        logger.warning("Spotify poll failed: %s", exc)
        return None

    if proc.returncode != 0:
        err = stderr.decode("utf-8", errors="replace").strip()
        logger.warning("osascript error: %s", err or f"exit {proc.returncode}")
        return None

    return parse_osascript_output(stdout.decode("utf-8", errors="replace"))
