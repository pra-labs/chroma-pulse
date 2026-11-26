"""Managed async subprocess wrapper for the `melk --daemon` BLE bridge."""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Awaitable, Callable, Literal, Optional

logger = logging.getLogger(__name__)

BleStatus = Literal["connected", "scanning", "bt_off", "disconnected"]
MELK_BIN = os.environ.get("MELK_BIN_PATH") or "/Users/abhipro/.local/bin/melk"

DEFAULT_BLE_DETAILS: dict[BleStatus, str] = {
    "connected": "Connected: MELK-OA10 42",
    "scanning": "Light unplugged / scanning…",
    "bt_off": "Bluetooth is turned off",
    "disconnected": "Light disconnected",
}


def parse_ble_state(line: str) -> Optional[tuple[BleStatus, str]]:
    """Infer BLE connection state and human-readable detail from a daemon stdout line."""
    lower = line.strip().lower()
    if not lower:
        return None
    if lower.startswith("state:bt_off"):
        return ("bt_off", "Bluetooth is turned off")
    if lower.startswith("state:bt_unauthorized"):
        return ("bt_off", "Bluetooth permission required")
    if lower.startswith("state:scanning") or "reconnecting" in lower or "scanning" in lower or "connecting" in lower:
        return ("scanning", "Light unplugged / scanning…")
    if lower.startswith("state:disconnected") or "not connected" in lower or "disconnected" in lower:
        return ("disconnected", "Light disconnected")
    if lower.startswith("state:connected") or lower == "status connected" or lower == "connected" or "ready" in lower:
        return ("connected", "Connected: MELK-OA10 42")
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
    ) -> None:
        self._melk_path = melk_path or os.environ.get("MELK_BIN_PATH") or MELK_BIN
        self._on_status_change = on_status_change
        self._status: BleStatus = "disconnected"
        self._detail: str = DEFAULT_BLE_DETAILS["disconnected"]
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._supervisor_task: Optional[asyncio.Task[None]] = None
        self._stop_event = asyncio.Event()
        self._write_lock = asyncio.Lock()

    @property
    def status(self) -> BleStatus:
        """Current BLE connection state."""
        return self._status

    @property
    def detail(self) -> str:
        """Human-readable BLE connection detail."""
        return self._detail

    async def _set_status(self, new_status: BleStatus, detail: Optional[str] = None) -> None:
        resolved_detail = detail if detail is not None else DEFAULT_BLE_DETAILS[new_status]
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
        """Start the daemon supervisor task."""
        if self._supervisor_task and not self._supervisor_task.done():
            return
        self._stop_event.clear()
        self._supervisor_task = asyncio.create_task(self._supervise(), name="ble-supervisor")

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
            parsed = parse_ble_state(line)
            if parsed:
                await self._set_status(parsed[0], parsed[1])

    async def _supervise(self) -> None:
        """Keep `melk --daemon` running, restarting with backoff if it crashes."""
        backoff = 1.0
        loop = asyncio.get_running_loop()
        while not self._stop_event.is_set():
            started_at = loop.time()
            try:
                await self._set_status("scanning", "Light unplugged / scanning…")
                self._proc = await asyncio.create_subprocess_exec(
                    self._melk_path,
                    "--daemon",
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
        """Send RECONNECT to the running daemon, or start it if not running."""
        proc = self._proc
        if proc and proc.returncode is None:
            await self._set_status("scanning", "Light unplugged / scanning…")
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
