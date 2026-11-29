import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger("chroma-pulse.sck")


def resolve_sck_binary() -> str:
    """Resolve the sck_sampler binary path."""
    env_path = os.environ.get("SCK_BIN_PATH", "").strip()
    if env_path and os.path.exists(env_path):
        return env_path

    local_bin = Path.home() / ".local" / "bin" / "sck_sampler"
    if local_bin.exists():
        return str(local_bin)

    repo_bin = Path(__file__).resolve().parent.parent / "ble-bridge" / "sck_sampler"
    if repo_bin.exists():
        return str(repo_bin)

    return "sck_sampler"


async def list_sources() -> dict[str, Any]:
    """Run `sck_sampler --list-sources` and return parsed displays/windows."""
    bin_path = resolve_sck_binary()
    proc = await asyncio.create_subprocess_exec(
        bin_path,
        "--list-sources",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    raw = stdout.decode("utf-8", errors="replace").strip()
    if not raw:
        err = stderr.decode("utf-8", errors="replace").strip()
        return {"displays": [], "windows": [], "error": err or f"exit {proc.returncode}"}

    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
            if "displays" in data or "windows" in data:
                return data
            if data.get("type") == "status":
                return {"displays": [], "windows": [], "status": data}
        except json.JSONDecodeError:
            continue

    return {"displays": [], "windows": [], "error": "Invalid JSON from sck_sampler"}


class SCKManager:
    """Supervises the `sck_sampler` subprocess and dispatches frame/audio/status events."""

    def __init__(
        self,
        on_frame: Optional[Callable[[str, str, list[int]], Any]] = None,
        on_audio: Optional[Callable[[float], Any]] = None,
        on_status: Optional[Callable[[str, str], Any]] = None,
    ) -> None:
        self.on_frame = on_frame
        self.on_audio = on_audio
        self.on_status = on_status
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._reader_task: Optional[asyncio.Task] = None
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running and self._proc is not None and self._proc.returncode is None

    async def start(
        self,
        mode: str = "both",
        source_type: str = "display",
        source_id: Optional[int] = None,
    ) -> None:
        await self.stop()

        bin_path = resolve_sck_binary()
        args = [bin_path, "--mode", mode, "--source-type", source_type]
        if source_id is not None:
            args.extend(["--source-id", str(source_id)])

        self._proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self._running = True
        self._reader_task = asyncio.create_task(self._read_loop())

    async def stop(self) -> None:
        self._running = False
        if self._reader_task and not self._reader_task.done():
            self._reader_task.cancel()
            try:
                await self._reader_task
            except asyncio.CancelledError:
                pass
        self._reader_task = None

        if self._proc and self._proc.returncode is None:
            try:
                self._proc.terminate()
                await asyncio.wait_for(self._proc.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                self._proc.kill()
                await self._proc.wait()
            except ProcessLookupError:
                pass
        self._proc = None

    async def _invoke(self, cb: Optional[Callable[..., Any]], *args: Any) -> None:
        if cb is None:
            return
        res = cb(*args)
        if asyncio.iscoroutine(res):
            await res

    async def _read_loop(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        try:
            while self._running:
                line_bytes = await self._proc.stdout.readline()
                if not line_bytes:
                    break
                line = line_bytes.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue

                mtype = msg.get("type")
                if mtype == "frame":
                    await self._invoke(
                        self.on_frame,
                        msg.get("primary_hex", "#000000"),
                        msg.get("secondary_hex", "#000000"),
                        msg.get("rgb", [0, 0, 0]),
                    )
                elif mtype == "audio":
                    await self._invoke(self.on_audio, float(msg.get("energy", 0.0)))
                elif mtype == "status":
                    await self._invoke(
                        self.on_status,
                        msg.get("state", "unknown"),
                        msg.get("detail", ""),
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("SCKManager read loop error: %s", exc)
        finally:
            self._running = False
