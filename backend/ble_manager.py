"""Managed async subprocess wrapper for the `melk --daemon` BLE bridge."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal, Optional

logger = logging.getLogger(__name__)

BleStatus = Literal["connected", "scanning", "bt_off", "disconnected"]
_DEFAULT_REPO_MELK = Path(__file__).resolve().parent.parent / "ble-bridge" / "melk"
_LOCAL_MELK = Path.home() / ".local" / "bin" / "melk"
MELK_BIN = (
    os.environ.get("MELK_BIN_PATH", "").strip()
    or (str(_LOCAL_MELK) if _LOCAL_MELK.exists() else str(_DEFAULT_REPO_MELK))
)
CONFIG_PATH = Path.home() / "Library" / "Application Support" / "ChromaPulse" / "config.json"


def load_ble_config() -> tuple[bool, Optional[dict[str, str]]]:
    """Load persisted BLE enabled flag and selected_device from config.json."""
    try:
        if not CONFIG_PATH.exists():
            return (False, None)
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        selected_raw = data.get("selected_device")
        selected: Optional[dict[str, str]] = None
        if isinstance(selected_raw, dict) and isinstance(selected_raw.get("uuid"), str) and selected_raw["uuid"].strip():
            selected = {
                "uuid": selected_raw["uuid"].strip(),
                "name": str(selected_raw.get("name") or "BLE Light").strip(),
            }
        if selected is None:
            return (False, None)
        ble_enabled = bool(data.get("ble_enabled", True))
        return (ble_enabled, selected)
    except Exception as exc:
        logger.warning("Failed to load BLE config: %s", exc)
        return (False, None)


def load_extra_ble_devices() -> list[dict[str, str]]:
    """Load additional BLE lights from config.json key `extra_ble_devices` ([{uuid, name}, ...])."""
    try:
        if not CONFIG_PATH.exists():
            return []
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        out: list[dict[str, str]] = []
        for item in data.get("extra_ble_devices") or []:
            if isinstance(item, dict) and isinstance(item.get("uuid"), str) and item["uuid"].strip():
                out.append({"uuid": item["uuid"].strip(), "name": str(item.get("name") or "BLE Light").strip()})
        return out
    except Exception as exc:
        logger.warning("Failed to load extra BLE devices: %s", exc)
        return []


def save_ble_config(ble_enabled: bool, selected_device: Optional[dict[str, str]]) -> None:
    """Persist BLE enabled flag and selected_device to config.json."""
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
        existing["ble_enabled"] = bool(ble_enabled and selected_device is not None)
        existing["selected_device"] = selected_device
        CONFIG_PATH.write_text(json.dumps(existing, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.warning("Failed to save BLE config: %s", exc)


def parse_ble_state(line: str, device_name: str = "BLE Light") -> Optional[tuple[BleStatus, str]]:
    """Infer BLE connection state and human-readable detail from a daemon stdout line."""
    lower = line.strip().lower()
    if not lower:
        return None
    if lower.startswith("state:bt_off"):
        return ("bt_off", "Bluetooth is turned off")
    if lower.startswith("state:bt_unauthorized"):
        return ("bt_off", "Bluetooth permission required")
    if lower.startswith("state:scanning") or "reconnecting" in lower or "scanning" in lower or "connecting" in lower:
        return ("scanning", f"{device_name} · Scanning…")
    if lower.startswith("state:disconnected") or "not connected" in lower or "disconnected" in lower:
        return ("disconnected", f"{device_name} · Disconnected")
    if lower.startswith("state:connected") or lower == "status connected" or lower == "connected" or "ready" in lower:
        return ("connected", f"{device_name} · Connected")
    return None


def parse_ble_status(line: str) -> Optional[BleStatus]:
    """Infer BLE connection state from a daemon stdout line."""
    parsed = parse_ble_state(line)
    return parsed[0] if parsed else None


class BLEManager:
    """Spawns and supervises `melk --daemon` with auto-restart and stdin command piping."""

    def __init__(
        self,
        on_status_change: Optional[Callable[[BleStatus, str], Awaitable[None]]] = None,
        melk_path: Optional[str] = None,
        device_uuid: Optional[str] = None,
        device_name: Optional[str] = None,
        enabled: bool = False,
    ) -> None:
        self._melk_path = melk_path or os.environ.get("MELK_BIN_PATH") or MELK_BIN
        self._on_status_change = on_status_change
        self._device_uuid: Optional[str] = device_uuid
        self._device_name: Optional[str] = device_name
        self._enabled: bool = bool(enabled and device_uuid)
        self._status: BleStatus = "disconnected"
        self._detail: str = "Visualizer Only" if not self._enabled else f"{self._device_label} · Disconnected"
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._supervisor_task: Optional[asyncio.Task[None]] = None
        self._stop_event = asyncio.Event()
        self._write_lock = asyncio.Lock()

    @property
    def _device_label(self) -> str:
        return self._device_name or "BLE Light"

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def device_uuid(self) -> Optional[str]:
        return self._device_uuid

    @property
    def device_name(self) -> Optional[str]:
        return self._device_name

    @property
    def status(self) -> BleStatus:
        """Current BLE connection state."""
        return self._status

    @property
    def detail(self) -> str:
        """Human-readable BLE connection detail."""
        return self._detail

    async def _set_status(self, new_status: BleStatus, detail: Optional[str] = None) -> None:
        if detail is not None:
            resolved_detail = detail
        elif not self._enabled:
            resolved_detail = "Visualizer Only"
        else:
            resolved_detail = f"{self._device_label} · {new_status.capitalize()}"
        if new_status == self._status and resolved_detail == self._detail:
            return
        self._status = new_status
        self._detail = resolved_detail
        logger.info("BLE status -> %s (%s)", new_status, resolved_detail)
        if self._on_status_change:
            try:
                await self._on_status_change(new_status, resolved_detail)
            except Exception as exc:
                logger.warning("BLE status callback error: %s", exc)

    async def start(self) -> None:
        """Start the daemon supervisor task if BLE is enabled and a device UUID is set."""
        if not self._enabled or not self._device_uuid:
            await self._set_status("disconnected", "Visualizer Only")
            return
        if self._supervisor_task and not self._supervisor_task.done():
            return
        self._stop_event.clear()
        self._supervisor_task = asyncio.create_task(self._supervise(), name="ble-supervisor")

    async def configure(
        self,
        enabled: bool,
        device_uuid: Optional[str] = None,
        device_name: Optional[str] = None,
    ) -> None:
        """Reconfigure the active BLE device or switch to Visualizer-Only mode."""
        await self.stop()
        self._device_uuid = device_uuid
        self._device_name = device_name
        self._enabled = bool(enabled and device_uuid)
        if self._enabled:
            await self.start()
        else:
            await self._set_status("disconnected", "Visualizer Only")

    async def scan_devices(self) -> list[dict[str, Any]]:
        """Run `melk --scan` and return discovered BLE light peripherals."""
        try:
            proc = await asyncio.create_subprocess_exec(
                self._melk_path,
                "--scan",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=8.0)
            if proc.returncode != 0:
                logger.warning("melk --scan failed: %s", stderr.decode("utf-8", errors="replace").strip())
                return []
            raw = stdout.decode("utf-8", errors="replace").strip()
            parsed = json.loads(raw) if raw else []
            return parsed if isinstance(parsed, list) else []
        except Exception as exc:
            logger.warning("BLE scan failed: %s", exc)
            return []

    async def stop(self) -> None:
        """Stop the daemon and supervisor cleanly."""
        self._stop_event.set()
        proc = self._proc
        if proc and proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=3.0)
            except ProcessLookupError:
                pass
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                    await proc.wait()
                except ProcessLookupError:
                    pass
        if self._supervisor_task:
            self._supervisor_task.cancel()
            try:
                await self._supervisor_task
            except asyncio.CancelledError:
                pass
            self._supervisor_task = None
        await self._set_status("disconnected")

    async def shutdown_with_off(self) -> None:
        """Send OFF to the LED strip, allow BLE transmission, and stop the daemon cleanly."""
        proc = self._proc
        if proc and proc.returncode is None and proc.stdin is not None:
            async with self._write_lock:
                try:
                    proc.stdin.write(b"OFF\n")
                    await proc.stdin.drain()
                except (BrokenPipeError, ConnectionResetError, ProcessLookupError):
                    pass
            await asyncio.sleep(0.15)
        await self.stop()

    async def _read_stream(self, stream: Optional[asyncio.StreamReader], is_stderr: bool = False) -> None:
        """Read lines from stdout/stderr until EOF."""
        if stream is None:
            return
        while True:
            raw = await stream.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            if is_stderr:
                logger.debug("melk stderr: %s", line)
            else:
                logger.debug("melk stdout: %s", line)
            parsed = parse_ble_state(line, device_name=self._device_label)
            if parsed:
                await self._set_status(parsed[0], parsed[1])

    async def _supervise(self) -> None:
        """Keep `melk --daemon --uuid <uuid>` running, restarting with backoff if it crashes."""
        backoff = 1.0
        loop = asyncio.get_running_loop()
        while not self._stop_event.is_set() and self._enabled and self._device_uuid:
            started_at = loop.time()
            try:
                await self._set_status("scanning", f"{self._device_label} · Scanning…")
                self._proc = await asyncio.create_subprocess_exec(
                    self._melk_path,
                    "--daemon",
                    "--uuid",
                    self._device_uuid,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                await asyncio.gather(
                    self._read_stream(self._proc.stdout, is_stderr=False),
                    self._read_stream(self._proc.stderr, is_stderr=True),
                )
                rc = await self._proc.wait()
                if loop.time() - started_at >= 10.0:
                    backoff = 1.0
                if not self._stop_event.is_set():
                    logger.warning("melk daemon exited unexpectedly (code %s); restarting in %.1fs", rc, backoff)
                    await self._set_status("disconnected")
            except FileNotFoundError:
                logger.error("melk binary not found at %s", self._melk_path)
                await self._set_status("disconnected")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if not self._stop_event.is_set():
                    logger.warning("melk daemon error: %s; restarting in %.1fs", exc, backoff)
                    await self._set_status("disconnected")
            finally:
                self._proc = None

            if self._stop_event.is_set():
                break
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
            except asyncio.TimeoutError:
                pass
            backoff = min(backoff * 2.0, 10.0)

    async def send_command(self, command: str) -> bool:
        """Write a single newline-terminated command to the daemon's stdin."""
        if command.startswith(("RGB ", "FADE ")) and self._status != "connected":
            return False
        async with self._write_lock:
            proc = self._proc
            if not proc or proc.returncode is not None or proc.stdin is None:
                return False
            try:
                proc.stdin.write(f"{command}\n".encode("utf-8"))
                await proc.stdin.drain()
                return True
            except (BrokenPipeError, ConnectionResetError, ProcessLookupError):
                return False

    async def reconnect(self) -> bool:
        """Send RECONNECT to the running daemon, or start it if enabled."""
        if not self._enabled or not self._device_uuid:
            return False
        proc = self._proc
        if proc and proc.returncode is None:
            await self._set_status("scanning", f"{self._device_label} · Scanning…")
            return await self.send_command("RECONNECT")
        await self.start()
        return True

    async def turn_on(self) -> bool:
        """Send ON command to the LED strip."""
        return await self.send_command("ON")

    async def turn_off(self) -> bool:
        """Send OFF command to the LED strip."""
        return await self.send_command("OFF")

    async def set_brightness(self, level: int) -> bool:
        """Send BRIGHTNESS <0-100> command."""
        clamped = max(0, min(100, int(level)))
        return await self.send_command(f"BRIGHTNESS {clamped}")

    async def set_rgb(self, r: int, g: int, b: int) -> bool:
        """Send immediate RGB <r> <g> <b> command."""
        cr, cg, cb = (max(0, min(255, int(c))) for c in (r, g, b))
        return await self.send_command(f"RGB {cr} {cg} {cb}")

    async def fade_rgb(self, r: int, g: int, b: int, duration_ms: int = 800) -> bool:
        """Send smooth FADE <r> <g> <b> <duration_ms> command."""
        cr, cg, cb = (max(0, min(255, int(c))) for c in (r, g, b))
        dur = max(0, int(duration_ms))
        return await self.send_command(f"FADE {cr} {cg} {cb} {dur}")

    async def set_effect(self, mode: int, speed: int = 0x50) -> bool:
        """Send EFFECT <mode_hex> <speed_hex> command to the LED strip."""
        cmode = max(0, min(255, int(mode)))
        cspeed = max(0, min(255, int(speed)))
        return await self.send_command(f"EFFECT {cmode:02X} {cspeed:02X}")

    async def set_speed(self, speed: int) -> bool:
        """Send SPEED <speed_hex> command to the LED strip."""
        cspeed = max(0, min(255, int(speed)))
        return await self.send_command(f"SPEED {cspeed:02X}")

    async def send_raw_hex(self, hex_str: str) -> bool:
        """Validate 1-20 hex bytes and send RAW <hex_bytes> command."""
        cleaned = hex_str.replace("0x", "").replace("0X", "")
        cleaned = "".join(cleaned.split())
        if not cleaned or len(cleaned) % 2 != 0:
            return False
        num_bytes = len(cleaned) // 2
        if num_bytes < 1 or num_bytes > 20:
            return False
        try:
            bytes.fromhex(cleaned)
        except ValueError:
            return False
        return await self.send_command(f"RAW {cleaned.upper()}")


class BLEFanout:
    """Drives several BLE lights as one: commands go to every member, status is 'connected' if any member is.

    The primary member (the selected device) owns the status callback and the scan/configure API.
    """

    def __init__(self, members: list[BLEManager]) -> None:
        self._members = members

    @property
    def primary(self) -> BLEManager:
        return self._members[0]

    @property
    def status(self) -> BleStatus:
        if any(m.status == "connected" for m in self._members):
            return "connected"
        return self.primary.status

    @property
    def detail(self) -> str:
        return self.primary.detail

    async def _broadcast_bool(self, method: str, *args: Any) -> bool:
        results = await asyncio.gather(*(getattr(m, method)(*args) for m in self._members))
        return any(results)

    async def _broadcast_none(self, method: str) -> None:
        await asyncio.gather(*(getattr(m, method)() for m in self._members))

    async def start(self) -> None:
        await self._broadcast_none("start")

    async def stop(self) -> None:
        await self._broadcast_none("stop")

    async def shutdown_with_off(self) -> None:
        await self._broadcast_none("shutdown_with_off")

    async def configure(
        self,
        enabled: bool,
        device_uuid: Optional[str] = None,
        device_name: Optional[str] = None,
    ) -> None:
        """Reconfigure the primary light; extra lights follow the enabled flag (Visualizer-Only stops them all)."""
        await self.primary.configure(enabled=enabled, device_uuid=device_uuid, device_name=device_name)
        await asyncio.gather(
            *(m.configure(enabled=enabled, device_uuid=m.device_uuid, device_name=m.device_name) for m in self._members[1:])
        )

    async def scan_devices(self) -> list[dict[str, Any]]:
        return await self.primary.scan_devices()

    async def reconnect(self) -> bool:
        return await self._broadcast_bool("reconnect")

    async def turn_on(self) -> bool:
        return await self._broadcast_bool("turn_on")

    async def turn_off(self) -> bool:
        return await self._broadcast_bool("turn_off")

    async def set_brightness(self, level: int) -> bool:
        return await self._broadcast_bool("set_brightness", level)

    async def set_rgb(self, r: int, g: int, b: int) -> bool:
        return await self._broadcast_bool("set_rgb", r, g, b)

    async def fade_rgb(self, r: int, g: int, b: int, duration_ms: int = 800) -> bool:
        return await self._broadcast_bool("fade_rgb", r, g, b, duration_ms)

    async def set_effect(self, mode: int, speed: int = 0x50) -> bool:
        return await self._broadcast_bool("set_effect", mode, speed)

    async def set_speed(self, speed: int) -> bool:
        return await self._broadcast_bool("set_speed", speed)

    async def send_raw_hex(self, hex_str: str) -> bool:
        return await self._broadcast_bool("send_raw_hex", hex_str)
