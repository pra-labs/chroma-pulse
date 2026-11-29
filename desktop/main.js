const {
  app,
  BrowserWindow,
  Tray,
  Menu,
  globalShortcut,
  nativeImage,
  screen,
} = require("electron");
const { spawn, spawnSync } = require("child_process");
const fs = require("fs");
const http = require("http");
const os = require("os");
const path = require("path");

const API_BASE = "http://127.0.0.1:8765";
const STATUS_URL = `${API_BASE}/api/status`;
const CONTROL_URL = `${API_BASE}/api/control`;

let mainWindow = null;
let tray = null;
let backendProcess = null;
let isQuitting = false;
let boundsSaveTimer = null;
const overlayWindows = new Map();

const DEFAULT_BOUNDS = { width: 1360, height: 840 };

function getWindowBoundsPath() {
  return path.join(app.getPath("userData"), "window-bounds.json");
}

function loadWindowBounds() {
  try {
    const raw = fs.readFileSync(getWindowBoundsPath(), "utf8");
    const parsed = JSON.parse(raw);
    const bounds = {
      width:
        typeof parsed.width === "number" && parsed.width >= 680
          ? parsed.width
          : DEFAULT_BOUNDS.width,
      height:
        typeof parsed.height === "number" && parsed.height >= 540
          ? parsed.height
          : DEFAULT_BOUNDS.height,
    };
    if (Number.isFinite(parsed.x) && Number.isFinite(parsed.y)) {
      bounds.x = parsed.x;
      bounds.y = parsed.y;
    }
    return bounds;
  } catch {
    return { ...DEFAULT_BOUNDS };
  }
}

function saveWindowBoundsNow() {
  if (!mainWindow || mainWindow.isDestroyed()) {
    return;
  }
  try {
    const bounds = mainWindow.getBounds();
    fs.mkdirSync(app.getPath("userData"), { recursive: true });
    fs.writeFileSync(getWindowBoundsPath(), JSON.stringify(bounds, null, 2), "utf8");
  } catch (err) {
    console.error("Failed to save window bounds:", err);
  }
}

function scheduleSaveWindowBounds() {
  if (boundsSaveTimer) {
    clearTimeout(boundsSaveTimer);
  }
  boundsSaveTimer = setTimeout(() => {
    boundsSaveTimer = null;
    saveWindowBoundsNow();
  }, 250);
}

function checkBackendStatus(timeoutMs = 1000) {
  return new Promise((resolve) => {
    const req = http.get(STATUS_URL, { timeout: timeoutMs }, (res) => {
      res.resume();
      resolve(res.statusCode >= 200 && res.statusCode < 500);
    });
    req.on("timeout", () => {
      req.destroy();
      resolve(false);
    });
    req.on("error", () => {
      resolve(false);
    });
  });
}

function resolvePythonExecutable(repoRoot) {
  const candidates = [
    path.join(repoRoot, ".venv", "bin", "python"),
    path.join(app.getPath("userData"), "venv", "bin", "python"),
    "/Users/abhipro/Developer/Github/chroma-pulse/.venv/bin/python",
  ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) {
      return candidate;
    }
  }
  return "python3";
}

function cleanupStaleProcesses() {
  const targets = [
    ["pkill", ["-f", "uvicorn backend.main:app"]],
    ["pkill", ["-f", "melk --daemon"]],
  ];
  for (const [cmd, args] of targets) {
    try {
      spawnSync(cmd, args, { stdio: "ignore" });
    } catch {
      // Ignore cleanup errors
    }
  }

  try {
    const res = spawnSync("lsof", ["-ti", ":8765"], { encoding: "utf8" });
    if (res.status === 0 && res.stdout) {
      const pids = res.stdout.trim().split(/\s+/).filter(Boolean);
      for (const pidStr of pids) {
        const pid = Number(pidStr);
        if (Number.isInteger(pid) && pid > 0 && pid !== process.pid) {
          try {
            process.kill(pid, "SIGKILL");
          } catch {
            // Process already exited
          }
        }
      }
    }
  } catch {
    // Ignore lsof errors
  }
}

async function ensureBackendRunning() {
  const alreadyUp = await checkBackendStatus(1000);
  if (alreadyUp) {
    return;
  }

  const repoRoot = path.resolve(__dirname, "..");
  const pythonBin = resolvePythonExecutable(repoRoot);
  const backendCwd = app.isPackaged ? process.resourcesPath : repoRoot;
  const env = {
    ...process.env,
    MELK_BIN_PATH: app.isPackaged
      ? path.join(process.resourcesPath, "melk")
      : path.join(os.homedir(), ".local", "bin", "melk"),
    NOWPLAYING_BIN_PATH: app.isPackaged
      ? path.join(process.resourcesPath, "nowplaying")
      : path.join(os.homedir(), ".local", "bin", "nowplaying"),
    SCK_BIN_PATH: app.isPackaged
      ? path.join(process.resourcesPath, "sck_sampler")
      : path.join(os.homedir(), ".local", "bin", "sck_sampler"),
  };
  if (app.isPackaged) {
    env.CHROMA_CACHE_DIR = path.join(app.getPath("userData"), "chroma-cache");
  }

  backendProcess = spawn(
    pythonBin,
    ["-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "8765"],
    {
      cwd: backendCwd,
      env,
      stdio: "ignore",
      detached: true,
    }
  );

  backendProcess.on("exit", () => {
    backendProcess = null;
  });

  const deadline = Date.now() + 12000;
  while (Date.now() < deadline) {
    if (await checkBackendStatus(1000)) {
      return;
    }
    await new Promise((r) => setTimeout(r, 250));
  }
}

function stopBackend() {
  if (!backendProcess || backendProcess.killed || backendProcess.exitCode !== null) {
    return Promise.resolve();
  }

  const proc = backendProcess;
  const pid = proc.pid;
  backendProcess = null;

  if (!pid) {
    return Promise.resolve();
  }

  return new Promise((resolve) => {
    let settled = false;
    const finish = () => {
      if (!settled) {
        settled = true;
        resolve();
      }
    };

    proc.once("exit", finish);

    try {
      process.kill(-pid, "SIGTERM");
    } catch {
      finish();
      return;
    }

    const forceTimer = setTimeout(() => {
      if (proc.exitCode === null && !proc.killed) {
        try {
          process.kill(-pid, "SIGKILL");
        } catch {
          // Process group already exited
        }
      }
      finish();
    }, 1000);
    forceTimer.unref();
  });
}

function createWindow() {
  const bounds = loadWindowBounds();
  mainWindow = new BrowserWindow({
    ...bounds,
    minWidth: 680,
    minHeight: 540,
    titleBarStyle: "hiddenInset",
    trafficLightPosition: { x: 16, y: 16 },
    vibrancy: "under-window",
    backgroundColor: "#0a0a0c",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.loadURL(API_BASE);

  mainWindow.on("resize", scheduleSaveWindowBounds);
  mainWindow.on("move", scheduleSaveWindowBounds);

  mainWindow.on("close", (event) => {
    if (boundsSaveTimer) {
      clearTimeout(boundsSaveTimer);
      boundsSaveTimer = null;
    }
    saveWindowBoundsNow();

    if (!isQuitting && process.platform === "darwin") {
      event.preventDefault();
      mainWindow.hide();
    }
  });

  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

function createOverlayWindowForDisplay(display) {
  const { x, y, width, height } = display.bounds;
  const win = new BrowserWindow({
    x,
    y,
    width,
    height,
    transparent: true,
    frame: false,
    hasShadow: false,
    focusable: false,
    skipTaskbar: true,
    resizable: false,
    movable: false,
    show: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  win.setIgnoreMouseEvents(true, { forward: true });
  win.setAlwaysOnTop(true, "screen-saver");
  win.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  win.loadURL(`${API_BASE}/edge-overlay.html`);

  win.once("ready-to-show", () => {
    if (!win.isDestroyed()) {
      win.showInactive();
    }
  });

  win.on("closed", () => {
    overlayWindows.delete(display.id);
  });

  return win;
}

function syncOverlayWindows() {
  if (isQuitting) return;
  const displays = screen.getAllDisplays();
  const activeIds = new Set(displays.map((d) => d.id));

  for (const [id, win] of overlayWindows.entries()) {
    if (!activeIds.has(id)) {
      if (win && !win.isDestroyed()) {
        win.destroy();
      }
      overlayWindows.delete(id);
    }
  }

  for (const display of displays) {
    const existing = overlayWindows.get(display.id);
    if (existing && !existing.isDestroyed()) {
      existing.setBounds(display.bounds);
      existing.setIgnoreMouseEvents(true, { forward: true });
      existing.setAlwaysOnTop(true, "screen-saver");
      existing.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
    } else {
      overlayWindows.set(display.id, createOverlayWindowForDisplay(display));
    }
  }
}

function destroyOverlayWindows() {
  for (const [, win] of overlayWindows.entries()) {
    if (win && !win.isDestroyed()) {
      win.destroy();
    }
  }
  overlayWindows.clear();
}

function toggleWindowVisibility() {
  if (!mainWindow) {
    createWindow();
    return;
  }
  if (mainWindow.isVisible() && mainWindow.isFocused()) {
    mainWindow.hide();
  } else {
    mainWindow.show();
    mainWindow.focus();
  }
}

async function fetchStatusJson() {
  const res = await fetch(STATUS_URL);
  if (!res.ok) {
    throw new Error(`Status HTTP ${res.status}`);
  }
  return res.json();
}

async function postControl(payload, timeoutMs = 0) {
  const controller = timeoutMs > 0 ? new AbortController() : null;
  const timer =
    controller && timeoutMs > 0
      ? setTimeout(() => controller.abort(), timeoutMs)
      : null;
  try {
    const res = await fetch(CONTROL_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: controller ? controller.signal : undefined,
    });
    if (!res.ok) {
      throw new Error(`Control HTTP ${res.status}`);
    }
  } finally {
    if (timer) {
      clearTimeout(timer);
    }
  }
}

function createTray() {
  const trayIconPath = path.join(__dirname, "assets", "trayTemplate.png");
  let trayIcon = nativeImage.createEmpty();
  if (fs.existsSync(trayIconPath)) {
    const loaded = nativeImage.createFromPath(trayIconPath);
    if (!loaded.isEmpty()) {
      loaded.setTemplateImage(true);
      trayIcon = loaded;
    }
  }
  tray = new Tray(trayIcon);
  if (trayIcon.isEmpty()) {
    tray.setTitle("ChromaPulse");
  }
  tray.setToolTip("ChromaPulse");

  const contextMenu = Menu.buildFromTemplate([
    {
      label: "Show / Hide Window",
      click: () => toggleWindowVisibility(),
    },
    {
      label: "Toggle Zen Mode",
      click: () => {
        if (mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.webContents.send("toggle-zen");
        }
      },
    },
    {
      label: "Toggle Minimalist Mode",
      click: () => {
        if (mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.webContents.send("toggle-minimal");
        }
      },
    },
    { type: "separator" },
    {
      label: "Light Power On/Off",
      click: async () => {
        try {
          const status = await fetchStatusJson();
          const cur = Boolean(status.power);
          await postControl({ power: !cur });
        } catch (err) {
          console.error("Failed to toggle power:", err);
        }
      },
    },
    {
      label: "Toggle Auto-Sync",
      click: async () => {
        try {
          const status = await fetchStatusJson();
          const cur = Boolean(status.auto_sync);
          await postControl({ auto_sync: !cur });
        } catch (err) {
          console.error("Failed to toggle auto_sync:", err);
        }
      },
    },
    { type: "separator" },
    {
      label: "Quit ChromaPulse",
      click: () => {
        app.quit();
      },
    },
  ]);

  tray.setContextMenu(contextMenu);
}

const gotSingleInstanceLock = app.requestSingleInstanceLock();
if (!gotSingleInstanceLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) {
        mainWindow.restore();
      }
      mainWindow.show();
      mainWindow.focus();
    } else {
      createWindow();
    }
  });

  app.whenReady().then(async () => {
    cleanupStaleProcesses();
    await ensureBackendRunning();
    createWindow();
    createTray();
    syncOverlayWindows();

    screen.on("display-added", syncOverlayWindows);
    screen.on("display-removed", syncOverlayWindows);
    screen.on("display-metrics-changed", syncOverlayWindows);

    globalShortcut.register("CommandOrControl+Shift+L", () => {
      toggleWindowVisibility();
    });
  });
}

app.on("activate", () => {
  if (!gotSingleInstanceLock) {
    return;
  }
  if (mainWindow) {
    mainWindow.show();
    mainWindow.focus();
  } else {
    createWindow();
  }
});

app.on("before-quit", async (event) => {
  if (!isQuitting) {
    event.preventDefault();
    isQuitting = true;

    try {
      await postControl({ power: false }, 600);
    } catch {
      // Backend may already be down
    }

    await new Promise((r) => setTimeout(r, 200));
    destroyOverlayWindows();
    await stopBackend();
    cleanupStaleProcesses();
    globalShortcut.unregisterAll();
    app.exit(0);
  }
});

app.on("will-quit", () => {
  globalShortcut.unregisterAll();
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});
