# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

No test, lint, or typecheck tooling exists in the repo. Verify changes by running the app and hitting the API.

- **Run backend (dev):** `./run.sh` — activates `.venv`, kills stale `uvicorn`/`melk --daemon` processes, then serves `backend.main:app` on `0.0.0.0:8765`. Dashboard at `http://127.0.0.1:8765`.
- **Run backend manually:** `.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8765`
- **Desktop app:** `cd desktop && npm install && npm start` (Electron; spawns the backend itself). Package with `npm run build` (arm64 `.dmg`/dir into `desktop/dist`).
- **Agent CLI:** `npm run cli -- <command> [--json]` from the root (or `npm run cli` from `desktop/`). Targets `CHROMA_API_URL` (default `http://127.0.0.1:8765`). Run `npm run cli -- help` for the command list (`status`, `simulate-track`, `simulate-idle`, `poll-now`, `set-ui`, `test-light`, `set-edge`, `sck-sources`, `sck-mode`, `set-effect`, `ble-raw`).
- **Swift helper binaries:** `ble-bridge/melk`, `ble-bridge/nowplaying`, `ble-bridge/sck_sampler` are compiled from the matching `.swift` sources. No build script exists in the repo. The backend resolves them from env vars (`MELK_BIN_PATH`, `NOWPLAYING_BIN_PATH`, `SCK_BIN_PATH`), then `~/.local/bin/`, then `ble-bridge/`. Note `ble-bridge/libmediaremote_shim.dylib` is a loose build artifact; `mediaremote_shim.swift` is its source.
- **Python deps:** `requirements.txt` (fastapi, uvicorn[standard], pillow). Python 3 in `.venv`.

## Architecture

The backend is the hub. It owns one `AppState` and fans changes out to the browser over SSE, while driving physical lights through subprocess bridges. The pieces that only make sense together:

**Inputs (what's playing)**
- `media_watcher.py` polls the `nowplaying` Swift binary (0.5s while playing, 1.0s idle) for any macOS Now Playing source. `control_media()` sends transport commands through the same binary.
- `sck_manager.py` supervises `sck_sampler`, a ScreenCaptureKit process that streams screen-edge colour frames (and optionally audio) for "Ambient Edge" / live-sampling modes. It is started and stopped by `_sync_sck_lifecycle()` in `main.py`, gated on active playback.
- `backend/spotify_watcher.py` is dead code: nothing imports it. Playback detection is `media_watcher.py`.

**Track-change pipeline** (`_on_track_change` in `main.py`)
1. Idle/paused handling is debounced through `_inactive_since`; a new track id (`make_track_hash`) triggers the pipeline.
2. `color_engine.py` extracts the 4-swatch palette from artwork (Pillow, HSV saturation boost) and caches it.
3. `lyrics_engine.py` fetches LRCLIB synced lyrics (async task) and caches them on disk under `CHROMA_CACHE_DIR`.
4. `AppState` updates and SSE subscribers are notified.

**Outputs (lights)**
- `ble_manager.py` runs `melk --daemon --uuid <uuid>` as a supervised subprocess and writes text commands (`ON`, `OFF`, `BRIGHTNESS`, `RGB`, `FADE`, effect commands) to its stdin. It restarts with backoff on crash. The Swift side speaks GATT `FFF0`/`FFF3`.
- `wled_manager.py` drives WLED/ESP32 devices over HTTP `/json/state` for setup and UDP DRGB on port 21324 for streaming.
- `motion_loop()` in `main.py` is the single animation driver. It ticks every 60ms (about 16.7Hz; the cap keeps BLE characteristic `FFF3` from saturating), and picks a target colour by mode: `static`, `gradient_drift` (two-colour album gradient), or `beat_sync` (`_BeatDetector`). It sends to BLE and/or WLED only when connected, and skips frames while paused.

**Server surface** (`main.py`)
- Pydantic payloads validate everything; `POST /api/control` is the main state mutator. Other route groups: `/api/ble/*`, `/api/wled/config`, `/api/sck/*`, `/api/edge-light`, `/api/ui`, `/api/media/playback` (alias `/api/spotify/playback`), and `/api/debug/*` for simulation.
- `GET /api/stream` is the SSE channel the frontend subscribes to; it is fed by `AppState`'s subscriber fan-out.
- Persisted settings live in `~/Library/Application Support/ChromaPulse/config.json`. BLE and WLED write to the same file without clobbering each other. Do not write it from elsewhere.
- The backend serves the frontend statically from `frontend/` (`FRONTEND_DIR`).

**Frontend** (`frontend/`): plain static files with no build step. `app.js` is a single file that consumes `/api/stream` via `EventSource` and POSTs to the endpoints above. `edge-overlay.html` is a separate click-through window for the screen-edge overlay, used by the desktop app on each display.

**Desktop** (`desktop/main.js`): Electron shell. It spawns `uvicorn backend.main:app` on `127.0.0.1:8765` using the repo's `.venv` Python. In a packaged build it runs from `process.resourcesPath` with bundled `melk`, `nowplaying`, and `sck_sampler`, and it exports the `*_BIN_PATH` env vars the backend reads. It also provides the menu-bar tray, the `Cmd+Shift+L` shortcut, and the overlay windows. Shutdown kills the backend process and anything still on port 8765.

## Gotchas

- **Bind address mismatch:** `run.sh` binds `0.0.0.0`, but the README and the Electron app use `127.0.0.1`. Don't assume the server is LAN-private when running via `run.sh`.
- **Stale processes:** `run.sh` pkills `uvicorn backend.main:app` and `melk --daemon` before starting. Launching a second backend without it leaves the old one holding port 8765.
- **Paused = no output:** `motion_loop` intentionally sends nothing when playback is paused or nothing is connected. An empty light is not necessarily a bug.
