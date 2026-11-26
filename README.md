# ChromaPulse

> Synchronize an Apex Neon RGBIC Rope Light Lite (`MELK-OA10 42`) with macOS Spotify Desktop via BLE. Features Verci-style word-by-word kinetic lyrics (LRCLIB), 2-color album gradient drift, and reactive beat syncing.

## Architecture

### 1. Swift Bridge (`ble-bridge/`)
- **Core:** `melk.swift` compiled to `~/.local/bin/melk`.
- **Protocol:** Communicates over GATT `FFF0`/`FFF3` characteristics.
- **Modes:** Standalone CLI tools and `--daemon` mode for persistent BLE stdin stream processing.

### 2. Backend (`backend/` — Python 3 + FastAPI + Uvicorn)
- `spotify_watcher.py`: Tracks local macOS Spotify playback via `osascript`.
- `color_engine.py`: Extracts 4-swatch palettes using Pillow with HSV saturation boosting.
- `lyrics_engine.py`: Processes LRCLIB data for kinetic word-by-word synchronization.
- `ble_manager.py`: Manages `melk --daemon` subprocess and connection state.
- `main.py`: Orchestrates REST, SSE (`/api/stream`), and the Physical LED Motion Engine.

### 3. Frontend (`frontend/`)
- **Dashboard:** Verci-inspired kinetic lyrics and ambient visualizers (`Kinetic`, `Codestyle`, `Constellation`, `Messages`).

### 4. Desktop (`desktop/`)
- **Platform:** Native macOS Electron app (`arm64`).
- **Features:** Auto-managed FastAPI backend, Menu Bar Tray integration, and `Cmd+Shift+L` global shortcut.

## Quick Start

### Web Mode
Run the development server and access the dashboard:
```bash
./run.sh
# Accessible at http://127.0.0.1:8765
```

### Desktop Mode (macOS)
Install dependencies and launch the native application:
```bash
cd desktop
npm install
npm start
```

### Build Distribution
Package the application into a `.dmg` file:
```bash
cd desktop
npm run build
```

## CLI Usage

| Command | Description |
| :--- | :--- |
| `melk on` | Power on the LED strip |
| `melk off` | Power off the LED strip |
| `melk color <hex\|name\|r g b>` | Set manual color |
| `melk brightness <0-100>` | Set brightness level |
| `melk --daemon` | Run persistent BLE stdin daemon (`ON`, `OFF`, `BRIGHTNESS`, `RGB`, `FADE`) |
