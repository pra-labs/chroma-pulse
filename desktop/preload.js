const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("chromaDesktop", {
  isElectron: true,
  platform: process.platform,
  onToggleZen: (cb) => ipcRenderer.on("toggle-zen", cb),
  onToggleMinimal: (cb) => ipcRenderer.on("toggle-minimal", cb),
});
