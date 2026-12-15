const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("skydiveAPI", {
  getPermissions: () => ipcRenderer.invoke("get-permissions"),
  requestPermission: (kind) => ipcRenderer.invoke("request-permission", kind),
  setHudHeight: (h) => ipcRenderer.invoke("set-hud-height", h),
  setHudSize: (width, height) => ipcRenderer.invoke("set-hud-size", { width, height }),
  setHudPassthrough: (ignore) => ipcRenderer.invoke("set-hud-passthrough", ignore),
  setStreamVisible: (visible) => ipcRenderer.invoke("set-stream-visible", visible),
  onToggleMicShortcut: (cb) => ipcRenderer.on("shortcut-toggle-mic", cb),
  onEmergencyStopShortcut: (cb) => ipcRenderer.on("shortcut-emergency-stop", cb),
});
