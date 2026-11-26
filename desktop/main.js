const {
  app,
  BrowserWindow,
  Tray,
  Menu,
  globalShortcut,
  nativeImage,
} = require("electron");
const { spawn } = require("child_process");
const fs = require("fs");
const http = require("http");
const path = require("path");

const API_BASE = "http://127.0.0.1:8765";
const STATUS_URL = `${API_BASE}/api/status`;
const CONTROL_URL = `${API_BASE}/api/control`;

let mainWindow = null;
let tray = null;
let backendProcess = null;
let isQuitting = false;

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
    path.join(repoRoot, "backend", ".venv", "bin", "python"),
  ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) {
      return candidate;
    }
  }
  return "python3";
}

async function ensureBackendRunning() {
  const alreadyUp = await checkBackendStatus(1000);
  if (alreadyUp) {
    return;
  }

  const repoRoot = path.resolve(__dirname, "..");
  const pythonBin = resolvePythonExecutable(repoRoot);

  backendProcess = spawn(
    pythonBin,
    ["-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "8765"],
    {
      cwd: repoRoot,
      stdio: "ignore",
      detached: false,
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
    return;
  }

  const proc = backendProcess;
  backendProcess = null;

  try {
    proc.kill("SIGTERM");
  } catch {
    return;
  }

  const forceTimer = setTimeout(() => {
    if (proc.exitCode === null && !proc.killed) {
      try {
        proc.kill("SIGKILL");
      } catch {
        // Process already exited
      }
    }
  }, 2000);
  forceTimer.unref();
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 820,
    minWidth: 900,
    minHeight: 620,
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

  mainWindow.on("close", (event) => {
    if (!isQuitting && process.platform === "darwin") {
      event.preventDefault();
      mainWindow.hide();
    }
  });

  mainWindow.on("closed", () => {
    mainWindow = null;
  });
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

async function postControl(payload) {
  const res = await fetch(CONTROL_URL, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(`Control HTTP ${res.status}`);
  }
}

function createTray() {
  tray = new Tray(nativeImage.createEmpty());
  tray.setTitle("ChromaPulse");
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

app.whenReady().then(async () => {
  await ensureBackendRunning();
  createWindow();
  createTray();

  globalShortcut.register("CommandOrControl+Shift+L", () => {
    toggleWindowVisibility();
  });
});

app.on("activate", () => {
  if (mainWindow) {
    mainWindow.show();
    mainWindow.focus();
  } else {
    createWindow();
  }
});

app.on("before-quit", () => {
  isQuitting = true;
  stopBackend();
});

app.on("will-quit", () => {
  globalShortcut.unregisterAll();
  stopBackend();
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});
