"""FastAPI server orchestrating Spotify watching, color extraction, and BLE sync."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal, Optional, Union

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.ble_manager import (
    BLEFanout,
    BLEManager,
    BleStatus,
    load_ble_config,
    load_extra_ble_devices,
    save_ble_config,
)
from backend.color_engine import ColorEngine, DEFAULT_PALETTE, format_swatch, rgb_to_hex
from backend.lyrics_engine import LyricsEngine
from backend.media_watcher import MediaWatcher, TrackInfo, control_media, make_track_hash, poll_media
from backend.sck_manager import SCKManager, list_sources as list_sck_sources
from backend.wled_manager import WLEDManager, WledStatus, load_wled_config, save_wled_config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
FADE_DURATION_MS = 800
LYRIC_OFFSET_MIN_MS = -10000
LYRIC_OFFSET_MAX_MS = 10000
DRIFT_SPEED_MIN_MS = 2000
DRIFT_SPEED_MAX_MS = 12000
MOTION_INTERVAL_SEC = 0.06  # ~16.7Hz (strictly <= 20Hz so FFF3 never saturates)
VALID_LYRIC_STYLES = {"kinetic", "codestyle", "constellation", "messages"}
VALID_LIGHT_MOTIONS = {"static", "gradient_drift", "beat_sync"}
VALID_EDGE_STYLES = {"all", "top", "reactive"}
VALID_EDGE_MODES = {"off", "static", "breathing", "music-reactive"} | VALID_EDGE_STYLES
LOOPBACK_DEVICE_KEYWORDS = ("blackhole", "loopback", "soundflower")


class ControlPayload(BaseModel):
    """JSON payload accepted by POST /api/control."""

    power: Optional[bool] = None
    brightness: Optional[int] = Field(default=None, ge=0, le=100)
    saturation_boost: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    auto_sync: Optional[bool] = None
    swatch_index: Optional[int] = Field(default=None, ge=0, le=3)
    secondary_swatch_index: Optional[int] = Field(default=None, ge=0, le=3)
    color: Optional[Union[str, list[int]]] = None
    light_motion: Optional[str] = None
    drift_speed_ms: Optional[int] = None
    lyric_offset_ms: Optional[int] = None
    lyric_offset_delta_ms: Optional[int] = None
    lyric_style: Optional[str] = None
    effect_mode: Optional[int] = Field(default=None, ge=0, le=255)
    effect_speed: Optional[int] = Field(default=None, ge=0, le=255)


class RawHexPayload(BaseModel):
    """JSON payload accepted by POST /api/ble/raw."""

    hex: str


class SCKConfigPayload(BaseModel):
    """JSON payload accepted by POST /api/sck/config."""

    source_mode: Optional[Literal["media", "sck_live"]] = None
    target_type: Optional[str] = None
    target_id: Optional[Union[str, int]] = None
    fps: Optional[int] = Field(default=None, ge=1, le=60)
    preview_capture: Optional[bool] = None


class PlaybackPayload(BaseModel):
    """JSON payload accepted by POST /api/spotify/playback and /api/media/playback."""

    action: Literal["playpause", "next", "previous", "seek"]
    position_ms: Optional[int] = Field(default=None, ge=0)
    position_sec: Optional[float] = Field(default=None, ge=0.0)


class BleDevicePayload(BaseModel):
    """JSON payload accepted by POST /api/ble/device."""

    uuid: Optional[str] = None
    name: Optional[str] = None
    ble_enabled: Optional[bool] = None


class WledConfigPayload(BaseModel):
    """JSON payload accepted by POST /api/wled/config."""

    enabled: bool = False
    host: Optional[str] = None


class SimulateTrackPayload(BaseModel):
    """JSON payload accepted by POST /api/debug/simulate-track."""

    title: str
    artist: Optional[str] = None
    album: Optional[str] = None
    source: Literal["chrome", "spotify", "apple-music"] = "chrome"
    artwork: Optional[str] = None
    duration: int = Field(default=180, ge=0)
    player_state: Literal["playing", "paused"] = "playing"


class UiStatePayload(BaseModel):
    """JSON payload accepted by POST /api/ui."""

    mode: Optional[str] = None
    zen: Optional[bool] = None
    minimal: Optional[bool] = None


class EdgeLightPayload(BaseModel):
    """JSON payload accepted by POST /api/edge-light."""

    enabled: Optional[bool] = None
    style: Optional[str] = None
    mode: Optional[str] = None
    sizePx: Optional[int] = Field(default=None, ge=8, le=80)
    thickness: Optional[int] = Field(default=None, ge=8, le=80)
    opacity: Optional[float] = Field(default=None, ge=0.0, le=100.0)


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


def _clamp_lyric_offset(offset_ms: int) -> int:
    """Clamp lyric timing offset to [-10000, 10000] ms."""
    return max(LYRIC_OFFSET_MIN_MS, min(LYRIC_OFFSET_MAX_MS, offset_ms))


def _clamp_drift_speed(speed_ms: int) -> int:
    """Clamp drift cycle period to [2000, 12000] ms."""
    return max(DRIFT_SPEED_MIN_MS, min(DRIFT_SPEED_MAX_MS, int(speed_ms)))


class AppState:
    """Centralized reactive state with SSE subscriber fan-out."""

    def __init__(self) -> None:
        ble_enabled, selected_device = load_ble_config()
        wled_enabled, wled_host = load_wled_config()
        self.ble_enabled: bool = ble_enabled
        self.selected_device: Optional[dict[str, str]] = selected_device
        self.ble_status: BleStatus = "disconnected"
        self.wled_enabled: bool = wled_enabled
        self.wled_host: Optional[str] = wled_host
        self.wled_status: WledStatus = "disconnected"
        self.wled_detail: str = f"WLED · {wled_host}" if (wled_enabled and wled_host) else "WLED Off"
        self.power: bool = True
        self.brightness: int = 100
        self.saturation_boost: float = 0.85
        self.auto_sync: bool = True
        self.primary_rgb: list[int] = list(DEFAULT_PALETTE[0])
        self.primary_hex: str = rgb_to_hex(DEFAULT_PALETTE[0])
        self.secondary_rgb: list[int] = list(DEFAULT_PALETTE[1])
        self.secondary_hex: str = rgb_to_hex(DEFAULT_PALETTE[1])
        self.active_rgb: list[int] = list(DEFAULT_PALETTE[0])
        self.active_hex: str = rgb_to_hex(DEFAULT_PALETTE[0])
        self.track: dict[str, Any] = TrackInfo().to_dict()
        self.palette: list[dict[str, Any]] = [format_swatch(c) for c in DEFAULT_PALETTE]
        self.lyrics: dict[str, Any] = _empty_lyrics()
        self.lyric_offset_ms: int = 0
        self.lyric_style: str = "kinetic"
        self.zen_mode: bool = False
        self.minimal_mode: bool = False
        self.edge_enabled: bool = False
        self.edge_style: str = "reactive"
        self.edge_thickness: int = 28
        self.edge_opacity: int = 65
        self._inactive_since: Optional[float] = None
        self._simulated: bool = False
        self.selected_swatch_index: Optional[int] = 0
        self.secondary_swatch_index: Optional[int] = 1
        self.light_motion: str = "static"
        self.drift_speed_ms: int = 6000
        self.source_mode: str = "media"
        self.sck_status: dict[str, Any] = {"running": False, "target": None, "fps": 15}
        self.ble_detail: str = (
            f"{selected_device['name']} · Scanning…"
            if (ble_enabled and selected_device)
            else "Visualizer Only"
        )
        self._subscribers: set[asyncio.Queue[str]] = set()
        self._lock = asyncio.Lock()

    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-serializable snapshot of the full application state."""
        return {
            "ble_enabled": self.ble_enabled,
            "selected_device": dict(self.selected_device) if self.selected_device else None,
            "ble_status": self.ble_status,
            "ble_detail": self.ble_detail,
            "wled_enabled": self.wled_enabled,
            "wled_host": self.wled_host,
            "wled_status": self.wled_status,
            "wled_detail": self.wled_detail,
            "power": self.power,
            "brightness": self.brightness,
            "saturation_boost": self.saturation_boost,
            "auto_sync": self.auto_sync,
            "primary_rgb": list(self.primary_rgb),
            "primary_hex": self.primary_hex,
            "secondary_rgb": list(self.secondary_rgb),
            "secondary_hex": self.secondary_hex,
            "active_rgb": list(self.active_rgb),
            "active_hex": self.active_hex,
            "track": dict(self.track),
            "palette": [dict(s) for s in self.palette],
            "lyrics": {
                **self.lyrics,
                "lines": list(self.lyrics.get("lines", [])),
            },
            "lyric_offset_ms": self.lyric_offset_ms,
            "lyric_style": self.lyric_style,
            "source_mode": self.source_mode,
            "sck_status": dict(self.sck_status),
            "zen_mode": self.zen_mode,
            "minimal_mode": self.minimal_mode,
            "edge_light": {
                "enabled": self.edge_enabled,
                "style": self.edge_style,
                "sizePx": self.edge_thickness,
                "opacity": self.edge_opacity,
            },
            "simulated": self._simulated,
            "selected_swatch_index": self.selected_swatch_index,
            "secondary_swatch_index": self.secondary_swatch_index,
            "light_motion": self.light_motion,
            "drift_speed_ms": self.drift_speed_ms,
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


def _set_primary_rgb(rgb: list[int] | tuple[int, int, int]) -> tuple[int, int, int]:
    """Update primary (and active) RGB/hex state without dispatching BLE."""
    r, g, b = (int(rgb[0]), int(rgb[1]), int(rgb[2]))
    state.primary_rgb = [r, g, b]
    state.primary_hex = rgb_to_hex((r, g, b))
    state.active_rgb = [r, g, b]
    state.active_hex = state.primary_hex
    return (r, g, b)


def _set_secondary_rgb(rgb: list[int] | tuple[int, int, int]) -> tuple[int, int, int]:
    """Update secondary RGB/hex state."""
    r, g, b = (int(rgb[0]), int(rgb[1]), int(rgb[2]))
    state.secondary_rgb = [r, g, b]
    state.secondary_hex = rgb_to_hex((r, g, b))
    return (r, g, b)


async def _apply_rgb(rgb: list[int] | tuple[int, int, int], fade: bool = True) -> None:
    """Update primary/active color state and dispatch BLE/WLED fade/set if in static mode."""
    r, g, b = _set_primary_rgb(rgb)
    if state.power and state.light_motion == "static":
        if fade:
            await asyncio.gather(
                ble_manager.fade_rgb(r, g, b, FADE_DURATION_MS),
                wled_manager.fade_rgb(r, g, b, FADE_DURATION_MS),
            )
        else:
            await asyncio.gather(
                ble_manager.set_rgb(r, g, b),
                wled_manager.set_rgb(r, g, b),
            )


async def _on_wled_status(status: WledStatus, detail: str) -> None:
    should_sync_on_connect = False
    brightness = 100
    rgb = (255, 255, 255)
    async with state._lock:
        prev_status = state.wled_status
        state.wled_status = status
        state.wled_detail = detail
        if (
            status == "connected"
            and prev_status != "connected"
            and state.auto_sync
            and state.power
        ):
            should_sync_on_connect = True
            brightness = state.brightness
            rgb = (
                int(state.active_rgb[0]),
                int(state.active_rgb[1]),
                int(state.active_rgb[2]),
            )
        state.broadcast()

    if should_sync_on_connect:
        await wled_manager.turn_on()
        await wled_manager.set_brightness(brightness)
        await wled_manager.set_rgb(rgb[0], rgb[1], rgb[2])


async def _on_ble_status(status: BleStatus, detail: str) -> None:
    should_sync_on_connect = False
    brightness = 100
    rgb = (255, 255, 255)
    async with state._lock:
        prev_status = state.ble_status
        state.ble_status = status
        state.ble_detail = detail
        if (
            status == "connected"
            and prev_status != "connected"
            and state.auto_sync
            and state.power
        ):
            should_sync_on_connect = True
            brightness = state.brightness
            rgb = (
                int(state.active_rgb[0]),
                int(state.active_rgb[1]),
                int(state.active_rgb[2]),
            )
        state.broadcast()

    if should_sync_on_connect:
        await ble_manager.turn_on()
        await ble_manager.set_brightness(brightness)
        await ble_manager.set_rgb(rgb[0], rgb[1], rgb[2])


async def _on_track_change(info: TrackInfo, force_simulated: bool = False) -> None:
    async with state._lock:
        if state._simulated and not force_simulated:
            return
        prev_track = state.track
        prev_id = prev_track.get("id")
        prev_name = prev_track.get("name")
        prev_artist = prev_track.get("artist")
        prev_player_state = prev_track.get("player_state")
        prev_artwork_url = prev_track.get("artwork_url")

        if not force_simulated and info.player_state != "playing":
            now_mono = time.monotonic()
            if state._inactive_since is None:
                state._inactive_since = now_mono
            elif now_mono - state._inactive_since >= 8.0 and prev_player_state != "stopped":
                state.track = TrackInfo(player_state="stopped", updated_at=info.updated_at).to_dict()
                state.palette = [format_swatch(c) for c in DEFAULT_PALETTE]
                state.lyrics = _empty_lyrics()
                state.selected_swatch_index = 0
                state.secondary_swatch_index = 1
                _set_primary_rgb(DEFAULT_PALETTE[0])
                _set_secondary_rgb(DEFAULT_PALETTE[1])
                await _sync_sck_lifecycle()
                state.broadcast()
                return
        else:
            state._inactive_since = None

        identity_changed = (info.id != prev_id) or (
            (info.name, info.artist) != (prev_name, prev_artist)
        )
        artwork_changed = bool(
            (info.artwork_url != prev_artwork_url)
            or (info.artwork_data and not prev_artwork_url)
        )
        track_dict = info.to_dict()
        if not track_dict.get("artwork_url") and info.id and (
            info.artwork_data or color_engine.get_cached_artwork_path(info.id) is not None
        ):
            track_dict["artwork_url"] = f"/api/artwork/{info.id}"
        state.track = track_dict
        await _sync_sck_lifecycle()

        lyrics_task: Optional[asyncio.Task[dict[str, Any]]] = None
        if identity_changed or artwork_changed:
            # Invalidate previous track's palette immediately so stale colors never persist.
            state.palette = [format_swatch(c) for c in DEFAULT_PALETTE]
            if identity_changed:
                state.lyric_offset_ms = 0
            if not info.id:
                state.lyrics = _empty_lyrics()
            else:
                if identity_changed and info.name:
                    lyrics_task = asyncio.create_task(
                        lyrics_engine.get_lyrics(
                            track_id=info.id,
                            track_name=info.name,
                            artist_name=info.artist or "",
                            album_name=info.album or "",
                            duration_ms=getattr(info, "duration_ms", 0) or 0,
                        )
                    )

                if info.artwork_data or info.artwork_url:
                    try:
                        state.palette = await color_engine.get_palette(
                            info.id,
                            info.artwork_url,
                            min_saturation=state.saturation_boost,
                            artwork_data=info.artwork_data,
                        )
                    except Exception as exc:
                        logger.warning("Palette fetch failed: %s", exc)

        transitioned_to_playing = (
            info.player_state == "playing" and prev_player_state != "playing"
        )
        if (identity_changed or artwork_changed) and state.auto_sync and state.palette:
            state.selected_swatch_index = 0
            _set_primary_rgb(state.palette[0]["rgb"])
            sec_idx = 1 if len(state.palette) > 1 else 0
            state.secondary_swatch_index = sec_idx
            _set_secondary_rgb(state.palette[sec_idx]["rgb"])

        if (
            state.auto_sync
            and info.player_state == "playing"
            and (identity_changed or artwork_changed or transitioned_to_playing)
            and state.palette
        ):
            state.selected_swatch_index = 0
            sec_idx = 1 if len(state.palette) > 1 else 0
            state.secondary_swatch_index = sec_idx
            _set_secondary_rgb(state.palette[sec_idx]["rgb"])
            await _apply_rgb(state.palette[0]["rgb"], fade=True)

        # Broadcast palette + active_hex immediately without waiting for LRCLIB lyrics.
        state.broadcast()

        if lyrics_task is not None:
            try:
                state.lyrics = await lyrics_task
            except Exception as exc:
                logger.warning("Lyrics fetch failed: %s", exc)
                state.lyrics = _empty_lyrics()
            state.broadcast()


_ble_members = [
    BLEManager(
        on_status_change=_on_ble_status,
        device_uuid=state.selected_device["uuid"] if state.selected_device else None,
        device_name=state.selected_device["name"] if state.selected_device else None,
        enabled=state.ble_enabled,
    )
]
_primary_uuid = state.selected_device["uuid"] if state.selected_device else None
for _extra in load_extra_ble_devices():
    if _extra["uuid"] != _primary_uuid:
        _ble_members.append(
            BLEManager(device_uuid=_extra["uuid"], device_name=_extra["name"], enabled=state.ble_enabled)
        )
ble_manager = BLEFanout(_ble_members)
wled_manager = WLEDManager(
    on_status_change=_on_wled_status,
    host=state.wled_host,
    enabled=state.wled_enabled,
)
media_watcher = MediaWatcher(on_change=_on_track_change, poll_interval=1.0)


class _BeatDetector:
    """Optional loopback audio beat detector with graceful 120 BPM fallback."""

    def __init__(self) -> None:
        self._stream: Any = None
        self._probed: bool = False
        self._using_audio: bool = False
        self._energy: float = 0.0
        self._peak: float = 0.05

    def start_if_available(self) -> None:
        """Attempt to open a loopback audio stream once; fall back silently if unavailable."""
        if self._probed:
            return
        self._probed = True
        try:
            import sounddevice as sd  # type: ignore[import-not-found]
        except Exception:
            logger.info("beat_sync: sounddevice not installed; using 120 BPM pulse fallback")
            return

        try:
            devices = sd.query_devices()
            device_idx: Optional[int] = None
            for idx, dev in enumerate(devices):
                name = str(dev.get("name", "")).lower()
                if dev.get("max_input_channels", 0) > 0 and any(
                    kw in name for kw in LOOPBACK_DEVICE_KEYWORDS
                ):
                    device_idx = idx
                    break
            if device_idx is None:
                logger.info("beat_sync: no loopback audio device found; using 120 BPM pulse fallback")
                return

            def _audio_callback(indata: Any, _frames: int, _time_info: Any, _status: Any) -> None:
                try:
                    # indata is a NumPy array of shape (frames, channels)
                    rms = float((indata ** 2).mean() ** 0.5)
                except Exception:
                    return
                self._peak = max(self._peak * 0.995, rms, 1e-4)
                norm = min(1.0, rms / self._peak)
                # Fast attack, smooth decay
                self._energy = norm if norm > self._energy else self._energy * 0.85 + norm * 0.15

            self._stream = sd.InputStream(
                device=device_idx,
                channels=1,
                samplerate=44100,
                blocksize=1024,
                callback=_audio_callback,
            )
            self._stream.start()
            self._using_audio = True
            logger.info("beat_sync: capturing loopback audio from device #%d", device_idx)
        except Exception as exc:
            logger.info("beat_sync: loopback capture unavailable (%s); using 120 BPM pulse fallback", exc)
            self.stop()

    def stop(self) -> None:
        """Close any active audio stream."""
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        self._using_audio = False

    def reset_probe(self) -> None:
        """Allow re-probing when re-entering beat_sync later."""
        self.stop()
        self._probed = False

    def sample_intensity(self, elapsed: float) -> float:
        """Return normalized [0.0, 1.0] beat intensity from audio or 120 BPM kick envelope."""
        if self._using_audio:
            return max(0.0, min(1.0, self._energy))
        # 120 BPM = 2.0 beats/sec (0.5s period), sharp kick attack + exponential decay
        phase = (elapsed * 2.0) % 1.0
        return math.exp(-5.0 * phase)


def _lerp_rgb(
    c1: tuple[int, int, int] | list[int],
    c2: tuple[int, int, int] | list[int],
    t: float,
    scale: float = 1.0,
) -> tuple[int, int, int]:
    """Linearly interpolate between two RGB colors and apply brightness scale."""
    clamped_t = max(0.0, min(1.0, t))
    clamped_s = max(0.0, min(1.0, scale))
    r = int(round((c1[0] + (c2[0] - c1[0]) * clamped_t) * clamped_s))
    g = int(round((c1[1] + (c2[1] - c1[1]) * clamped_t) * clamped_s))
    b = int(round((c1[2] + (c2[2] - c1[2]) * clamped_t) * clamped_s))
    return (
        max(0, min(255, r)),
        max(0, min(255, g)),
        max(0, min(255, b)),
    )


async def motion_loop() -> None:
    """Drive physical LED animations at ~16.7Hz (<= 20Hz) without saturating FFF3."""
    beat_detector = _BeatDetector()
    start_time = time.monotonic()
    last_sent_rgb: Optional[tuple[int, int, int]] = None
    last_static_target: Optional[tuple[int, int, int]] = None
    was_paused = True

    try:
        while True:
            await asyncio.sleep(MOTION_INTERVAL_SEC)

            paused = (
                not state.power
                or not state.auto_sync
                or state.track.get("player_state") != "playing"
                or (ble_manager.status != "connected" and wled_manager.status != "connected")
            )
            if paused:
                if not was_paused:
                    last_sent_rgb = None
                    last_static_target = None
                    beat_detector.reset_probe()
                    was_paused = True
                continue

            was_paused = False
            mode = state.light_motion
            primary = (int(state.primary_rgb[0]), int(state.primary_rgb[1]), int(state.primary_rgb[2]))
            secondary = (int(state.secondary_rgb[0]), int(state.secondary_rgb[1]), int(state.secondary_rgb[2]))
            elapsed = time.monotonic() - start_time

            if mode == "static":
                beat_detector.reset_probe()
                if last_static_target != primary:
                    last_static_target = primary
                    last_sent_rgb = primary
                    state.active_rgb = [primary[0], primary[1], primary[2]]
                    state.active_hex = rgb_to_hex(primary)
                    await asyncio.gather(
                        ble_manager.fade_rgb(primary[0], primary[1], primary[2], FADE_DURATION_MS),
                        wled_manager.fade_rgb(primary[0], primary[1], primary[2], FADE_DURATION_MS),
                    )
                continue

            last_static_target = None

            if mode == "gradient_drift":
                beat_detector.reset_probe()
                period_sec = max(2.0, min(12.0, state.drift_speed_ms / 1000.0))
                t = 0.5 * (1.0 - math.cos(2.0 * math.pi * elapsed / period_sec))
                target = _lerp_rgb(primary, secondary, t)
            elif mode == "beat_sync":
                beat_detector.start_if_available()
                pulse = beat_detector.sample_intensity(elapsed)
                # Blend from primary (trough) toward secondary (kick peak) with vivid brightness pulse
                scale = 0.45 + 0.55 * pulse
                target = _lerp_rgb(primary, secondary, pulse, scale=scale)
            else:
                continue

            if target != last_sent_rgb:
                last_sent_rgb = target
                state.active_rgb = [target[0], target[1], target[2]]
                state.active_hex = rgb_to_hex(target)
                await asyncio.gather(
                    ble_manager.set_rgb(target[0], target[1], target[2]),
                    wled_manager.set_rgb(target[0], target[1], target[2]),
                )
    except asyncio.CancelledError:
        beat_detector.stop()
        raise


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Manage BLE daemon, WLED controller, Now Playing watcher, and LED motion loop lifecycle."""
    await ble_manager.start()
    await wled_manager.start()
    await media_watcher.start()
    motion_task = asyncio.create_task(motion_loop(), name="led-motion-loop")
    try:
        yield
    finally:
        motion_task.cancel()
        try:
            await motion_task
        except asyncio.CancelledError:
            pass
        await media_watcher.stop()
        await wled_manager.turn_off()
        await wled_manager.stop()
        await ble_manager.shutdown_with_off()


app = FastAPI(title="ChromaPulse", lifespan=lifespan)


@app.get("/api/status")
async def get_status() -> dict[str, Any]:
    """Return the full current application state."""
    return state.snapshot()


@app.get("/api/artwork/{track_id}")
async def get_artwork(track_id: str) -> FileResponse:
    """Serve cached album artwork bytes for a given track hash."""
    art_path = color_engine.get_cached_artwork_path(track_id)
    if art_path is None:
        raise HTTPException(status_code=404, detail="Artwork not found")
    return FileResponse(art_path, media_type="image/jpeg")


@app.get("/api/ble/scan")
async def get_ble_scan() -> dict[str, Any]:
    """Scan for nearby MELK / ELK-BLEDOM / FFF0 BLE lights."""
    devices = await ble_manager.scan_devices()
    return {"devices": devices}


@app.post("/api/ble/device")
async def post_ble_device(payload: BleDevicePayload) -> dict[str, Any]:
    """Select a BLE light device or switch to Visualizer-Only mode."""
    async with state._lock:
        if payload.ble_enabled is False or not payload.uuid:
            state.ble_enabled = False
            if payload.uuid == "":
                state.selected_device = None
            save_ble_config(False, state.selected_device)
            await ble_manager.configure(
                enabled=False,
                device_uuid=state.selected_device["uuid"] if state.selected_device else None,
                device_name=state.selected_device["name"] if state.selected_device else None,
            )
            state.ble_status = "disconnected"
            state.ble_detail = "Visualizer Only"
        else:
            uuid = payload.uuid.strip()
            name = (payload.name or "BLE Light").strip()
            state.selected_device = {"uuid": uuid, "name": name}
            state.ble_enabled = True
            save_ble_config(True, state.selected_device)
            await ble_manager.configure(
                enabled=True,
                device_uuid=uuid,
                device_name=name,
            )
            state.ble_status = ble_manager.status
            state.ble_detail = ble_manager.detail
        state.broadcast()
        return state.snapshot()


@app.post("/api/ble/reconnect")
async def post_ble_reconnect() -> dict[str, Any]:
    """Trigger a manual BLE reconnect/rescan in the daemon."""
    await ble_manager.reconnect()
    return state.snapshot()


@app.post("/api/wled/config")
async def post_wled_config(payload: WledConfigPayload) -> dict[str, Any]:
    """Configure or disable the WLED / ESP32 Wi-Fi strip controller."""
    async with state._lock:
        host = payload.host.strip() if isinstance(payload.host, str) and payload.host.strip() else None
        enabled = bool(payload.enabled and host)
        state.wled_host = host
        state.wled_enabled = enabled
        save_wled_config(enabled, host)
        await wled_manager.configure(enabled=enabled, host=host)
        state.wled_status = wled_manager.status
        state.wled_detail = wled_manager.detail
        state.broadcast()
        return state.snapshot()


@app.post("/api/media/playback")
@app.post("/api/spotify/playback")
async def post_media_playback(payload: PlaybackPayload) -> dict[str, Any]:
    """Control system media playback and immediately refresh track state."""
    state._simulated = False
    pos_sec = payload.position_sec
    if pos_sec is None and payload.position_ms is not None:
        pos_sec = payload.position_ms / 1000.0
    await control_media(payload.action, position_sec=pos_sec)
    await asyncio.sleep(0.15)
    info = await poll_media()
    if info is not None:
        await _on_track_change(info)
    return state.snapshot()


_SOURCE_APP_MAP = {
    "chrome": "Google Chrome",
    "spotify": "Spotify",
    "apple-music": "Music",
}


@app.post("/api/debug/simulate-track")
async def post_simulate_track(payload: SimulateTrackPayload) -> dict[str, Any]:
    """Inject a mock track into live app state for automated UI, palette, and lyrics testing."""
    app_name = _SOURCE_APP_MAP.get(payload.source, "Google Chrome")
    art_url = None if (not payload.artwork or payload.artwork.lower() == "none") else payload.artwork.strip()
    album = payload.album or ("YouTube" if payload.source == "chrome" else None)
    now_ms = int(time.time() * 1000)
    track_id = make_track_hash(payload.title, payload.artist, album)
    info = TrackInfo(
        id=track_id,
        app_name=app_name,
        name=payload.title,
        artist=payload.artist,
        album=album,
        artwork_url=art_url,
        player_state=payload.player_state,
        duration_ms=int(payload.duration) * 1000,
        position_ms=0,
        updated_at=now_ms,
    )
    state._simulated = True
    await _on_track_change(info, force_simulated=True)
    return state.snapshot()


@app.post("/api/debug/simulate-idle")
async def post_simulate_idle() -> dict[str, Any]:
    """Transition the app cleanly into Media Idle state for automated testing."""
    state._simulated = True
    info = TrackInfo(player_state="stopped", updated_at=int(time.time() * 1000))
    await _on_track_change(info, force_simulated=True)
    return state.snapshot()


@app.get("/api/debug/poll-now")
async def get_debug_poll_now() -> dict[str, Any]:
    """Run one immediate cycle of macOS media detection with Automation diagnostics."""
    state._simulated = False
    info = await poll_media()
    if info is not None:
        await _on_track_change(info)

    diagnostics: dict[str, str] = {}
    for app_name, probe in (
        ("Google Chrome", 'tell application "System Events" to (name of processes) contains "Google Chrome"'),
        ("Spotify", 'tell application "System Events" to (name of processes) contains "Spotify"'),
        ("Music", 'tell application "System Events" to (name of processes) contains "Music"'),
    ):
        try:
            proc = await asyncio.create_subprocess_exec(
                "osascript",
                "-e",
                probe,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=2.0)
            if proc.returncode != 0:
                diagnostics[app_name] = stderr.decode("utf-8", errors="replace").strip() or f"exit {proc.returncode}"
            else:
                running = stdout.decode("utf-8", errors="replace").strip()
                diagnostics[app_name] = "running" if running == "true" else "not_running"
        except Exception as exc:
            diagnostics[app_name] = str(exc)

    return {
        "detected": info.to_dict() if info is not None else None,
        "diagnostics": diagnostics,
    }


@app.post("/api/ui")
async def post_ui_state(payload: UiStatePayload) -> dict[str, Any]:
    """Update UI visual mode, Zen mode, and Minimalist mode and broadcast over SSE."""
    async with state._lock:
        if payload.mode is not None:
            if payload.mode not in VALID_LYRIC_STYLES:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid mode: {payload.mode}. Must be one of {sorted(VALID_LYRIC_STYLES)}",
                )
            state.lyric_style = payload.mode
        if payload.zen is not None:
            state.zen_mode = bool(payload.zen)
            if state.zen_mode:
                state.minimal_mode = False
        if payload.minimal is not None:
            state.minimal_mode = bool(payload.minimal)
            if state.minimal_mode:
                state.zen_mode = False
        state.broadcast()
        return state.snapshot()


@app.post("/api/edge-light")
async def post_edge_light(payload: EdgeLightPayload) -> dict[str, Any]:
    """Configure system-wide multi-monitor Ambient Screen Edge Lighting."""
    async with state._lock:
        raw_style = payload.style if payload.style is not None else payload.mode
        if raw_style is not None:
            if raw_style not in VALID_EDGE_MODES:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid edge style: {raw_style}. Must be one of {sorted(VALID_EDGE_STYLES)}",
                )
            if raw_style == "off":
                state.edge_enabled = False
            elif raw_style in {"static", "all"}:
                state.edge_style = "all"
                if payload.enabled is None:
                    state.edge_enabled = True
            elif raw_style == "top":
                state.edge_style = "top"
                if payload.enabled is None:
                    state.edge_enabled = True
            else:
                state.edge_style = "reactive"
                if payload.enabled is None:
                    state.edge_enabled = True

        if payload.enabled is not None:
            state.edge_enabled = bool(payload.enabled)

        raw_size = payload.sizePx if payload.sizePx is not None else payload.thickness
        if raw_size is not None:
            state.edge_thickness = max(8, min(80, int(raw_size)))

        if payload.opacity is not None:
            val = float(payload.opacity)
            pct = int(round(val * 100)) if val <= 1.0 else int(round(val))
            state.edge_opacity = max(10, min(100, pct))

        state.broadcast()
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
                await asyncio.gather(ble_manager.turn_on(), wled_manager.turn_on())
                await asyncio.gather(
                    ble_manager.fade_rgb(
                        state.active_rgb[0],
                        state.active_rgb[1],
                        state.active_rgb[2],
                        FADE_DURATION_MS,
                    ),
                    wled_manager.fade_rgb(
                        state.active_rgb[0],
                        state.active_rgb[1],
                        state.active_rgb[2],
                        FADE_DURATION_MS,
                    ),
                )
            else:
                await asyncio.gather(ble_manager.turn_off(), wled_manager.turn_off())

        if payload.brightness is not None:
            state.brightness = payload.brightness
            await asyncio.gather(
                ble_manager.set_brightness(state.brightness),
                wled_manager.set_brightness(state.brightness),
            )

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
                if state.secondary_swatch_index is not None and state.secondary_swatch_index < len(state.palette):
                    _set_secondary_rgb(state.palette[state.secondary_swatch_index]["rgb"])

        if payload.auto_sync is not None:
            state.auto_sync = payload.auto_sync
            if state.auto_sync and state.palette:
                state.selected_swatch_index = 0
                sec_idx = 1 if len(state.palette) > 1 else 0
                state.secondary_swatch_index = sec_idx
                _set_secondary_rgb(state.palette[sec_idx]["rgb"])
                if state.track.get("player_state") == "playing":
                    await _apply_rgb(state.palette[0]["rgb"], fade=True)
                else:
                    _set_primary_rgb(state.palette[0]["rgb"])

        if payload.swatch_index is not None:
            if payload.swatch_index >= len(state.palette):
                raise HTTPException(status_code=400, detail="Swatch index out of range")
            state.selected_swatch_index = payload.swatch_index
            if payload.auto_sync is None:
                state.auto_sync = False
            await _apply_rgb(state.palette[payload.swatch_index]["rgb"], fade=True)

        if payload.secondary_swatch_index is not None:
            if payload.secondary_swatch_index >= len(state.palette):
                raise HTTPException(status_code=400, detail="Secondary swatch index out of range")
            state.secondary_swatch_index = payload.secondary_swatch_index
            _set_secondary_rgb(state.palette[payload.secondary_swatch_index]["rgb"])

        if payload.color is not None:
            try:
                rgb = _parse_color(payload.color)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            state.selected_swatch_index = None
            if payload.auto_sync is None:
                state.auto_sync = False
            await _apply_rgb(rgb, fade=True)

        if payload.light_motion is not None:
            if payload.light_motion not in VALID_LIGHT_MOTIONS:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid light_motion: {payload.light_motion}. Must be one of {sorted(VALID_LIGHT_MOTIONS)}",
                )
            state.light_motion = payload.light_motion

        if payload.drift_speed_ms is not None:
            state.drift_speed_ms = _clamp_drift_speed(payload.drift_speed_ms)

        if payload.lyric_offset_ms is not None:
            state.lyric_offset_ms = _clamp_lyric_offset(payload.lyric_offset_ms)

        if payload.lyric_offset_delta_ms is not None:
            state.lyric_offset_ms = _clamp_lyric_offset(
                state.lyric_offset_ms + payload.lyric_offset_delta_ms
            )

        if payload.lyric_style is not None:
            if payload.lyric_style not in VALID_LYRIC_STYLES:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid lyric_style: {payload.lyric_style}. Must be one of {sorted(VALID_LYRIC_STYLES)}",
                )
            state.lyric_style = payload.lyric_style

        if payload.effect_mode is not None:
            speed = payload.effect_speed if payload.effect_speed is not None else 0x50
            await ble_manager.set_effect(payload.effect_mode, speed)
        elif payload.effect_speed is not None:
            await ble_manager.set_speed(payload.effect_speed)

        state.broadcast()
        return state.snapshot()


async def _on_sck_frame(rgb: tuple[int, int, int]) -> None:
    """Drive BLE light when source_mode is sck_live and media is playing."""
    if (
        state.source_mode != "sck_live"
        or not state.power
        or state.track.get("player_state") != "playing"
    ):
        return
    r, g, b = rgb
    state.active_rgb = [r, g, b]
    state.active_hex = rgb_to_hex(rgb)
    await ble_manager.fade_rgb(r, g, b, duration_ms=120)
    state.broadcast()


sck_manager = SCKManager(on_frame=_on_sck_frame)


async def _sync_sck_lifecycle() -> None:
    """Start sck_manager only when playing (or preview_capture) in sck_live or beat_sync."""
    is_playing = state.track.get("player_state") == "playing"
    preview_capture = bool(state.sck_status.get("preview_capture"))
    need_video = state.source_mode == "sck_live" and (is_playing or preview_capture)
    need_audio = (
        not need_video
        and state.light_motion == "beat_sync"
        and (is_playing or preview_capture)
    )
    should_run = need_video or need_audio
    desired_mode = "both" if need_video else "audio"
    target_type = state.sck_status.get("target_type") or "display"
    target_id = state.sck_status.get("target")
    fps = state.sck_status.get("fps") or 15

    if should_run:
        if not state.sck_status.get("running") or state.sck_status.get("mode") != desired_mode:
            await sck_manager.start(
                mode=desired_mode,
                source_type=target_type,
                source_id=target_id,
            )
            state.sck_status = {
                "running": True,
                "mode": desired_mode,
                "target": target_id,
                "target_type": target_type,
                "fps": fps,
                "preview_capture": preview_capture,
            }
    elif state.sck_status.get("running"):
        await sck_manager.stop()
        state.sck_status = {
            "running": False,
            "mode": None,
            "target": target_id,
            "target_type": target_type,
            "fps": fps,
            "preview_capture": preview_capture,
        }


@app.post("/api/ble/raw")
async def post_ble_raw(payload: RawHexPayload) -> dict[str, Any]:
    """Send raw hex bytes (1-20 bytes) to the BLE light characteristic FFF3."""
    ok = await ble_manager.send_raw_hex(payload.hex)
    if not ok:
        raise HTTPException(status_code=400, detail="Invalid hex payload or BLE not connected")
    return {"ok": True}


@app.get("/api/sck/sources")
async def get_sck_sources() -> dict[str, Any]:
    """List available ScreenCaptureKit windows/displays."""
    sources = await list_sck_sources()
    return {"sources": sources}


@app.post("/api/sck/config")
async def post_sck_config(payload: SCKConfigPayload) -> dict[str, Any]:
    """Configure ScreenCaptureKit live color capture and source_mode."""
    async with state._lock:
        if payload.source_mode is not None:
            state.source_mode = payload.source_mode
        if (
            payload.target_id is not None
            or payload.target_type is not None
            or payload.fps is not None
            or payload.preview_capture is not None
        ):
            state.sck_status = {
                "running": bool(state.sck_status.get("running")),
                "mode": state.sck_status.get("mode"),
                "target": payload.target_id if payload.target_id is not None else state.sck_status.get("target"),
                "target_type": payload.target_type or state.sck_status.get("target_type") or "display",
                "fps": payload.fps or state.sck_status.get("fps") or 15,
                "preview_capture": (
                    payload.preview_capture
                    if payload.preview_capture is not None
                    else bool(state.sck_status.get("preview_capture"))
                ),
            }
        await _sync_sck_lifecycle()
        state.broadcast()
        return state.snapshot()


CONFIG_PATH = Path.home() / "Library" / "Application Support" / "ChromaPulse" / "config.json"


def _load_app_config() -> dict[str, Any]:
    try:
        if CONFIG_PATH.exists():
            return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _save_app_config(cfg: dict[str, Any]) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


class FavoriteEffectPayload(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    mode_hex: str = Field(min_length=1, max_length=6)
    speed_hex: str = Field(default="50", min_length=1, max_length=6)


class StepEffectPayload(BaseModel):
    delta: int = Field(ge=-213, le=213)
    current_hex: str = Field(default="87")
    speed_hex: str = Field(default="50")


@app.get("/api/ble/effects/favorites")
async def get_favorite_effects() -> dict[str, Any]:
    cfg = _load_app_config()
    return {"favorites": cfg.get("favorite_effects", [])}


@app.post("/api/ble/effects/favorites")
async def add_favorite_effect(payload: FavoriteEffectPayload) -> dict[str, Any]:
    cfg = _load_app_config()
    favs = [f for f in cfg.get("favorite_effects", []) if f.get("name") != payload.name]
    mode_clean = payload.mode_hex.upper().replace("0X", "").zfill(2)
    speed_clean = payload.speed_hex.upper().replace("0X", "").zfill(2)
    favs.append({"name": payload.name.strip(), "mode_hex": mode_clean, "speed_hex": speed_clean})
    cfg["favorite_effects"] = favs
    _save_app_config(cfg)
    return {"ok": True, "favorites": favs}


@app.delete("/api/ble/effects/favorites/{name}")
async def delete_favorite_effect(name: str) -> dict[str, Any]:
    cfg = _load_app_config()
    favs = [f for f in cfg.get("favorite_effects", []) if f.get("name") != name]
    cfg["favorite_effects"] = favs
    _save_app_config(cfg)
    return {"ok": True, "favorites": favs}


@app.post("/api/ble/effects/step")
async def step_ble_effect(payload: StepEffectPayload) -> dict[str, Any]:
    cur = int(payload.current_hex.replace("0x", "").replace("0X", ""), 16)
    nxt = (cur + payload.delta) % 213  # 0x00 - 0xD4
    spd = int(payload.speed_hex.replace("0x", "").replace("0X", ""), 16)
    ok = await ble_manager.set_effect(nxt, spd)
    return {"ok": ok, "mode_hex": f"{nxt:02X}", "speed_hex": f"{spd:02X}"}


if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
