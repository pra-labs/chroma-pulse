"""WLED / ESP32 Wi-Fi controller manager using HTTP JSON API + UDP DRGB streaming."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import urllib.request
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal, Optional

from backend.ble_manager import CONFIG_PATH

logger = logging.getLogger(__name__)

WledStatus = Literal["connected", "disconnected", "error"]
WLED_UDP_PORT = 21324
WLED_UDP_LED_COUNT = 300


def load_wled_config() -> tuple[bool, Optional[str]]:
    """Load persisted WLED enabled flag and host from config.json."""
    try:
        if not CONFIG_PATH.exists():
            return (False, None)
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        host_raw = data.get("wled_host")
        host = str(host_raw).strip() if isinstance(host_raw, str) and host_raw.strip() else None
        enabled = bool(data.get("wled_enabled", False) and host is not None)
        return (enabled, host)
    except Exception as exc:
        logger.warning("Failed to load WLED config: %s", exc)
        return (False, None)


def save_wled_config(enabled: bool, host: Optional[str]) -> None:
    """Persist WLED enabled flag and host to config.json without clobbering BLE settings."""
    try:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        existing: dict[str, Any] = {}
        if CONFIG_PATH.exists():
            try:
                loaded = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    existing = loaded
            except Exception:
                existing = {}
        cleaned_host = host.strip() if isinstance(host, str) and host.strip() else None
        existing["wled_enabled"] = bool(enabled and cleaned_host is not None)
        existing["wled_host"] = cleaned_host
        CONFIG_PATH.write_text(json.dumps(existing, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.warning("Failed to save WLED config: %s", exc)


class WLEDManager:
    """Controls a WLED ESP32 strip over HTTP `/json/state` and UDP DRGB."""

    def __init__(
        self,
        on_status_change: Optional[Callable[[WledStatus, str], Awaitable[None]]] = None,
        host: Optional[str] = None,
        enabled: bool = False,
    ) -> None:
        self._on_status_change = on_status_change
        self._host: Optional[str] = host.strip() if isinstance(host, str) and host.strip() else None
        self._enabled: bool = bool(enabled and self._host)
        self._status: WledStatus = "disconnected"
        self._detail: str = f"WLED · {self._host}" if self._enabled else "WLED Off"
        self._resolved_ip: Optional[str] = None
        self._udp_sock: Optional[socket.socket] = None
        self._led_count: int = WLED_UDP_LED_COUNT

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def host(self) -> Optional[str]:
        return self._host

    @property
    def status(self) -> WledStatus:
        return self._status

    @property
    def detail(self) -> str:
        return self._detail

    async def _set_status(self, new_status: WledStatus, detail: str) -> None:
        if new_status == self._status and detail == self._detail:
            return
        self._status = new_status
        self._detail = detail
        logger.info("WLED status -> %s (%s)", new_status, detail)
        if self._on_status_change:
            try:
                await self._on_status_change(new_status, detail)
            except Exception as exc:
                logger.warning("WLED status callback error: %s", exc)

    def _ensure_udp_socket(self) -> None:
        if self._udp_sock is None:
            self._udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self._udp_sock.setblocking(False)

    def _close_udp_socket(self) -> None:
        if self._udp_sock is not None:
            try:
                self._udp_sock.close()
            except Exception:
                pass
            self._udp_sock = None

    def _http_json_sync(self, path: str, payload: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        assert self._host is not None
        url = f"http://{self._host}{path}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if payload is not None else {}
        req = urllib.request.Request(
            url,
            data=data,
            headers=headers,
            method="POST" if payload is not None else "GET",
        )
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            return json.loads(raw) if raw else {}

    async def probe(self) -> bool:
        """Probe WLED `/json/info`, resolve IP for UDP, and update connection status."""
        if not self._enabled or not self._host:
            await self._set_status("disconnected", "WLED Off")
            return False
        try:
            info = await asyncio.to_thread(self._http_json_sync, "/json/info", None)
            leds = info.get("leds") if isinstance(info, dict) else None
            if isinstance(leds, dict) and isinstance(leds.get("count"), int) and leds["count"] > 0:
                self._led_count = min(490, max(1, leds["count"]))
            hostname = self._host.split(":", 1)[0]
            self._resolved_ip = await asyncio.to_thread(socket.gethostbyname, hostname)
            self._ensure_udp_socket()
            name = str(info.get("name") or self._host) if isinstance(info, dict) else self._host
            await self._set_status("connected", f"WLED · {name}")
            return True
        except Exception as exc:
            logger.warning("WLED probe failed (%s): %s", self._host, exc)
            self._resolved_ip = None
            await self._set_status("error", f"WLED Unreachable ({self._host})")
            return False

    async def start(self) -> None:
        """Start WLED manager and probe configured host if enabled."""
        if self._enabled and self._host:
            await self.probe()
        else:
            await self._set_status("disconnected", "WLED Off")

    async def stop(self) -> None:
        """Close UDP socket cleanly."""
        self._close_udp_socket()
        self._resolved_ip = None

    async def configure(self, enabled: bool, host: Optional[str]) -> None:
        """Update WLED host/enabled state and probe if enabled."""
        self._close_udp_socket()
        self._resolved_ip = None
        self._host = host.strip() if isinstance(host, str) and host.strip() else None
        self._enabled = bool(enabled and self._host)
        if self._enabled:
            await self.probe()
        else:
            await self._set_status("disconnected", "WLED Off")

    async def _post_state(self, payload: dict[str, Any]) -> bool:
        if not self._enabled or not self._host:
            return False
        try:
            await asyncio.to_thread(self._http_json_sync, "/json/state", payload)
            if self._status != "connected":
                await self._set_status("connected", f"WLED · {self._host}")
            return True
        except Exception as exc:
            logger.warning("WLED HTTP state update failed (%s): %s", self._host, exc)
            await self._set_status("error", f"WLED Unreachable ({self._host})")
            return False

    async def turn_on(self) -> bool:
        return await self._post_state({"on": True})

    async def turn_off(self) -> bool:
        return await self._post_state({"on": False})

    async def set_brightness(self, level: int) -> bool:
        bri = max(0, min(255, int(round(max(0, min(100, int(level))) * 2.55))))
        return await self._post_state({"on": bri > 0, "bri": bri})

    async def fade_rgb(self, r: int, g: int, b: int, duration_ms: int = 800) -> bool:
        cr, cg, cb = (max(0, min(255, int(c))) for c in (r, g, b))
        transition = max(0, int(round(duration_ms / 100.0)))
        return await self._post_state({
            "on": True,
            "transition": transition,
            "seg": [{"col": [[cr, cg, cb]]}],
        })

    async def set_rgb(self, r: int, g: int, b: int) -> bool:
        """Stream solid color via WLED UDP DRGB protocol (falls back to HTTP if IP unresolved)."""
        if not self._enabled or not self._host:
            return False
        cr, cg, cb = (max(0, min(255, int(c))) for c in (r, g, b))
        if self._resolved_ip and self._udp_sock is not None:
            try:
                packet = bytes([2, 2]) + bytes([cr, cg, cb]) * self._led_count
                self._udp_sock.sendto(packet, (self._resolved_ip, WLED_UDP_PORT))
                return True
            except OSError:
                pass
        return await self.fade_rgb(cr, cg, cb, duration_ms=0)

    async def set_gradient(
        self,
        colors: list[tuple[int, int, int]],
        phase: float = 0.0,
        brightness_scale: float = 1.0,
    ) -> bool:
        """Stream a smooth multi-zone spatial gradient across all LEDs via WLED UDP DRGB."""
        if not self._enabled or not self._host or not colors:
            return False
        if len(colors) == 1:
            r, g, b = colors[0]
            return await self.set_rgb(int(r * brightness_scale), int(g * brightness_scale), int(b * brightness_scale))

        if self._resolved_ip and self._udp_sock is not None:
            import math
            n = max(1, self._led_count)
            k = len(colors)
            scale = max(0.0, min(1.0, float(brightness_scale)))
            buf = bytearray([2, 2])
            for i in range(n):
                t = ((i / max(1, n - 1)) + phase) % 1.0
                pos = t * (k - 1)
                idx0 = int(pos) % k
                idx1 = (idx0 + 1) % k
                frac = 0.5 - 0.5 * math.cos(math.pi * (pos - int(pos)))
                c0, c1 = colors[idx0], colors[idx1]
                r = max(0, min(255, int((c0[0] + (c1[0] - c0[0]) * frac) * scale)))
                g = max(0, min(255, int((c0[1] + (c1[1] - c0[1]) * frac) * scale)))
                b = max(0, min(255, int((c0[2] + (c1[2] - c0[2]) * frac) * scale)))
                buf.extend((r, g, b))
            try:
                self._udp_sock.sendto(bytes(buf), (self._resolved_ip, WLED_UDP_PORT))
                return True
            except OSError:
                pass
        r, g, b = colors[0]
        return await self.fade_rgb(int(r * brightness_scale), int(g * brightness_scale), int(b * brightness_scale), duration_ms=0)
