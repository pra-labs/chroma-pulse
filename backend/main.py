"""FastAPI server orchestrating Spotify watching, color extraction, and BLE sync."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional, Union

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.ble_manager import BLEManager, BleStatus
from backend.color_engine import ColorEngine, DEFAULT_PALETTE, format_swatch, rgb_to_hex
from backend.lyrics_engine import LyricsEngine
from backend.spotify_watcher import SpotifyWatcher, TrackInfo

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
FADE_DURATION_MS = 800


class ControlPayload(BaseModel):
    """JSON payload accepted by POST /api/control."""

    power: Optional[bool] = None
    brightness: Optional[int] = Field(default=None, ge=0, le=100)
    saturation_boost: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    auto_sync: Optional[bool] = None
    swatch_index: Optional[int] = Field(default=None, ge=0, le=3)
    color: Optional[Union[str, list[int]]] = None


def _parse_color(color: Union[str, list[int]]) -> tuple[int, int, int]:
    """Parse '#RRGGBB' or [r, g, b] into a validated (r, g, b) tuple."""
    if isinstance(color, str):
        cleaned = color.strip().lstrip("#")
        if len(cleaned) != 6:
            raise ValueError("Hex color must be 6 hex digits")
        return (
            int(cleaned[0:2], 16),
            int(cleaned[2:4], 16),
            int(cleaned[4:6], 16),
        )
    if isinstance(color, list) and len(color) == 3:
        vals = tuple(int(c) for c in color)
        if any(c < 0 or c > 255 for c in vals):
            raise ValueError("RGB values must be in 0..255")
        return vals  # type: ignore[return-value]
    raise ValueError("Color must be #RRGGBB or [r, g, b]")


def _empty_lyrics() -> dict[str, Any]:
    """Return a fresh empty lyrics payload."""
    return {"synced": False, "status": "not_found", "lines": []}


class AppState:
    """Centralized reactive state with SSE subscriber fan-out."""

    def __init__(self) -> None:
        self.ble_status: BleStatus = "disconnected"
        self.power: bool = True
        self.brightness: int = 100
        self.saturation_boost: float = 0.85
        self.auto_sync: bool = True
        self.active_rgb: list[int] = list(DEFAULT_PALETTE[0])
        self.active_hex: str = rgb_to_hex(DEFAULT_PALETTE[0])
        self.track: dict[str, Any] = TrackInfo().to_dict()
        self.palette: list[dict[str, Any]] = [format_swatch(c) for c in DEFAULT_PALETTE]
        self.lyrics: dict[str, Any] = _empty_lyrics()
        self.selected_swatch_index: Optional[int] = 0
        self._subscribers: set[asyncio.Queue[str]] = set()
        self._lock = asyncio.Lock()

    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-serializable snapshot of the full application state."""
        return {
            "ble_status": self.ble_status,
            "power": self.power,
            "brightness": self.brightness,
            "saturation_boost": self.saturation_boost,
            "auto_sync": self.auto_sync,
            "active_rgb": list(self.active_rgb),
            "active_hex": self.active_hex,
            "track": dict(self.track),
            "palette": [dict(s) for s in self.palette],
            "lyrics": {
                **self.lyrics,
                "lines": list(self.lyrics.get("lines", [])),
            },
            "selected_swatch_index": self.selected_swatch_index,
        }

    def subscribe(self) -> asyncio.Queue[str]:
        """Register a new SSE subscriber queue."""
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=32)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        """Remove an SSE subscriber queue."""
        self._subscribers.discard(q)

    def broadcast(self) -> None:
        """Push the current state JSON to all active SSE subscribers."""
        payload = json.dumps(self.snapshot())
        for q in list(self._subscribers):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                pass


state = AppState()
color_engine = ColorEngine()
lyrics_engine = LyricsEngine()


async def _apply_rgb(rgb: list[int] | tuple[int, int, int], fade: bool = True) -> None:
    """Update active color state and dispatch the LED command if powered on."""
    r, g, b = (int(rgb[0]), int(rgb[1]), int(rgb[2]))
    state.active_rgb = [r, g, b]
    state.active_hex = rgb_to_hex((r, g, b))
    if state.power:
        if fade:
            await ble_manager.fade_rgb(r, g, b, FADE_DURATION_MS)
        else:
            await ble_manager.set_rgb(r, g, b)


async def _on_ble_status(status: BleStatus) -> None:
    async with state._lock:
        state.ble_status = status
        state.broadcast()


async def _on_track_change(info: TrackInfo) -> None:
    async with state._lock:
        prev_track = state.track
        prev_id = prev_track.get("id")
        prev_name = prev_track.get("name")
        prev_artist = prev_track.get("artist")
        prev_player_state = prev_track.get("player_state")

        identity_changed = (info.id != prev_id) or (
            (info.name, info.artist) != (prev_name, prev_artist)
        )
        state.track = info.to_dict()

        if identity_changed:
            if not info.id:
                state.lyrics = _empty_lyrics()
            else:
                async def _fetch_palette() -> list[dict[str, Any]]:
                    if info.id and info.artwork_url:
                        return await color_engine.get_palette(
                            info.id,
                            info.artwork_url,
                            min_saturation=state.saturation_boost,
                        )
                    return [format_swatch(c) for c in DEFAULT_PALETTE]

                async def _fetch_lyrics() -> dict[str, Any]:
                    if info.id and info.name and not info.id.startswith("spotify:ad:"):
                        return await lyrics_engine.get_lyrics(
                            track_id=info.id,
                            track_name=info.name,
                            artist_name=info.artist or "",
                            album_name=info.album or "",
                            duration_ms=getattr(info, "duration_ms", 0) or 0,
                        )
                    return _empty_lyrics()

                palette_res, lyrics_res = await asyncio.gather(
                    _fetch_palette(),
                    _fetch_lyrics(),
                    return_exceptions=True,
                )
                if isinstance(palette_res, Exception):
                    logger.warning("Palette fetch failed: %s", palette_res)
                else:
                    state.palette = palette_res

                if isinstance(lyrics_res, Exception):
                    logger.warning("Lyrics fetch failed: %s", lyrics_res)
                    state.lyrics = _empty_lyrics()
                else:
                    state.lyrics = lyrics_res

        transitioned_to_playing = (
            info.player_state == "playing" and prev_player_state != "playing"
        )
        if (
            state.auto_sync
            and info.player_state == "playing"
            and (identity_changed or transitioned_to_playing)
            and state.palette
        ):
            state.selected_swatch_index = 0
            await _apply_rgb(state.palette[0]["rgb"], fade=True)

        state.broadcast()


ble_manager = BLEManager(on_status_change=_on_ble_status)
spotify_watcher = SpotifyWatcher(on_change=_on_track_change, poll_interval=0.5)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Manage BLE daemon and Spotify watcher lifecycle."""
    await ble_manager.start()
    await spotify_watcher.start()
    try:
        yield
    finally:
        await spotify_watcher.stop()
        await ble_manager.stop()


app = FastAPI(title="Spotify Melk Sync", lifespan=lifespan)


@app.get("/api/status")
async def get_status() -> dict[str, Any]:
    """Return the full current application state."""
    return state.snapshot()


@app.get("/api/stream")
async def stream_status() -> StreamingResponse:
    """Server-Sent Events stream pushing state JSON on changes + keepalive."""
    queue = state.subscribe()

    async def event_generator():
        try:
            # Send initial state immediately upon connection.
            yield f"data: {json.dumps(state.snapshot())}\n\n"
            while True:
                try:
                    data = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {data}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            state.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/control")
async def post_control(payload: ControlPayload) -> dict[str, Any]:
    """Apply lighting, sync, or color control actions."""
    async with state._lock:
        if payload.power is not None:
            state.power = payload.power
            if state.power:
                await ble_manager.turn_on()
                await ble_manager.fade_rgb(
                    state.active_rgb[0],
                    state.active_rgb[1],
                    state.active_rgb[2],
                    FADE_DURATION_MS,
                )
            else:
                await ble_manager.turn_off()

        if payload.brightness is not None:
            state.brightness = payload.brightness
            await ble_manager.set_brightness(state.brightness)

        if payload.saturation_boost is not None:
            state.saturation_boost = payload.saturation_boost
            track_id = state.track.get("id")
            artwork_url = state.track.get("artwork_url")
            if track_id and artwork_url:
                state.palette = await color_engine.get_palette(
                    track_id,
                    artwork_url,
                    min_saturation=state.saturation_boost,
                )
                if state.selected_swatch_index is not None and state.selected_swatch_index < len(state.palette):
                    await _apply_rgb(state.palette[state.selected_swatch_index]["rgb"], fade=True)

        if payload.auto_sync is not None:
            state.auto_sync = payload.auto_sync
            if state.auto_sync and state.track.get("player_state") == "playing" and state.palette:
                state.selected_swatch_index = 0
                await _apply_rgb(state.palette[0]["rgb"], fade=True)

        if payload.swatch_index is not None:
            if payload.swatch_index >= len(state.palette):
                raise HTTPException(status_code=400, detail="Swatch index out of range")
            state.selected_swatch_index = payload.swatch_index
            if payload.auto_sync is None:
                state.auto_sync = False
            await _apply_rgb(state.palette[payload.swatch_index]["rgb"], fade=True)

        if payload.color is not None:
            try:
                rgb = _parse_color(payload.color)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            state.selected_swatch_index = None
            if payload.auto_sync is None:
                state.auto_sync = False
            await _apply_rgb(rgb, fade=True)

        state.broadcast()
        return state.snapshot()


if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
