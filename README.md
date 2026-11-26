# spotify-melk-sync

> Automatically syncs an Apex Neon RGBIC Rope Light Lite (`MELK-OA10 42`) over BLE to the currently playing song on the local macOS Spotify Desktop app.

## Architecture
- **Swift Bridge** (`ble-bridge/melk.swift`): Compiled to `~/.local/bin/melk`. Supports one-shot CLI commands and `--daemon` mode with 25Hz `FADE` interpolation over GATT `FFF0`/`FFF3`.
- **Backend** (`backend/` — Python 3 + FastAPI + Uvicorn):
  - `spotify_watcher.py`: Polls macOS Spotify Desktop playback via `osascript`.
  - `color_engine.py`: Extracts 4-swatch palettes using Pillow with HSV saturation boosting.
  - `ble_manager.py`: Manages the `melk --daemon` subprocess and connection state.
  - `main.py`: Exposes REST (`/api/status`, `/api/control`) and SSE (`/api/stream`) endpoints.
- **Frontend** (`frontend/`): Single-page dark-mode web dashboard served directly by FastAPI.

## Quick Start

1. **Compile Swift Bridge:**
   ```bash
   swiftc -O ble-bridge/melk.swift -o ~/.local/bin/melk
   ```

2. **Run Server:**
   ```bash
   ./run.sh
   ```
   Dashboard available at `http://localhost:8765`.

## CLI Usage

| Command | Description |
| :--- | :--- |
| `melk on` | Power on the LED strip |
| `melk off` | Power off the LED strip |
| `melk color <hex\|name\|r g b>` | Set manual color |
| `melk brightness <0-100>` | Set brightness level |
| `melk --daemon` | Run persistent BLE stdin daemon (`ON`, `OFF`, `BRIGHTNESS`, `RGB`, `FADE`) |
