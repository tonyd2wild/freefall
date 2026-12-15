const { app, BrowserWindow, globalShortcut, ipcMain, screen, session, shell, systemPreferences } = require("electron");
const { spawn } = require("child_process");
const fs = require("fs");
const http = require("http");
const path = require("path");

const BACKEND_HOST = "127.0.0.1";
const BACKEND_PORT = 8765;
const IS_MAC = process.platform === "darwin";
const IS_WIN = process.platform === "win32";
const PROJECT_ROOT = app.isPackaged ? process.resourcesPath : path.resolve(__dirname, "..");
const ICON_PATH = path.join(__dirname, "assets", IS_WIN ? "icon.ico" : "icon.png");
const HUD_INIT_W = 310;
const HUD_INIT_H = 64;

app.setName("Freefall");
if (IS_WIN) {
  app.setAppUserModelId("com.freefall.app");
}

let hudWindow = null;
let overlayWindow = null;
let backendProc = null;
let ownsBackend = false;

function findUvBinary() {
  const home = process.env.HOME || process.env.USERPROFILE || "";
  const candidates = IS_WIN
    ? [
        path.join(home, ".local", "bin", "uv.exe"),
        path.join(process.env.LOCALAPPDATA || "", "uv", "uv.exe"),
        "uv.exe",
        "uv",
      ]
    : [
        path.join(home, ".local", "bin", "uv"),
        "/opt/homebrew/bin/uv",
        "/usr/local/bin/uv",
        "uv",
      ];
  for (const cand of candidates) {
    if (cand === "uv" || cand === "uv.exe" || fs.existsSync(cand)) return cand;
  }
  return "uv";
}

function checkBackendHealth() {
  return new Promise((resolve) => {
    const req = http.get(
      { host: BACKEND_HOST, port: BACKEND_PORT, path: "/health", timeout: 800 },
      (res) => {
        let body = "";
        res.on("data", (d) => (body += d));
        res.on("end", () => {
          try {
            const parsed = JSON.parse(body);
            resolve(Boolean(parsed && parsed.ok));
          } catch {
            resolve(false);
          }
        });
      }
    );
    req.on("error", () => resolve(false));
    req.on("timeout", () => {
      req.destroy();
      resolve(false);
    });
  });
}

async function ensureBackendRunning() {
  if (await checkBackendHealth()) {
    console.log("[main] Reusing existing Freefall backend on 127.0.0.1:8765");
    return;
  }

  const uvBin = findUvBinary();
  const home = process.env.HOME || process.env.USERPROFILE || "";
  const sep = IS_WIN ? ";" : ":";
  const extraPath = IS_WIN
    ? `${path.join(home, ".local", "bin")}${sep}${process.env.PATH || ""}`
    : `${path.join(home, ".local", "bin")}${sep}/opt/homebrew/bin${sep}/usr/local/bin${sep}${process.env.PATH || ""}`;
  console.log(`[main] Spawning Python backend via ${uvBin} in ${PROJECT_ROOT}`);

  backendProc = spawn(uvBin, ["run", "python", "-m", "backend.server"], {
    cwd: PROJECT_ROOT,
    env: { ...process.env, PATH: extraPath },
    stdio: ["ignore", "pipe", "pipe"],
    windowsHide: true,
  });
  ownsBackend = true;

  backendProc.stdout.on("data", (d) => process.stdout.write(`[backend] ${d}`));
  backendProc.stderr.on("data", (d) => process.stderr.write(`[backend] ${d}`));
  backendProc.on("exit", (code) => {
    console.log(`[main] Backend exited with code ${code}`);
    backendProc = null;
  });

  for (let i = 0; i < 80; i++) {
    if (await checkBackendHealth()) {
      console.log("[main] Backend ready!");
      return;
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  console.warn("[main] Backend health check timed out; HUD will continue retrying via WebSocket.");
}

function createOverlayWindow() {
  const display = screen.getPrimaryDisplay();
  const { x, y, width, height } = display.bounds;

  overlayWindow = new BrowserWindow({
    x,
    y,
    width,
    height: IS_WIN ? Math.max(1, height - 1) : height,
    transparent: true,
    backgroundColor: "#00000000",
    frame: false,
    thickFrame: false,
    roundedCorners: false,
    resizable: false,
    movable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    alwaysOnTop: true,
    focusable: false,
    hasShadow: false,
    skipTaskbar: true,
    enableLargerThanScreen: !IS_WIN,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  if (IS_WIN) {
    overlayWindow.setMenu(null);
    overlayWindow.setMenuBarVisibility(false);
  }
  if (IS_MAC) {
    overlayWindow.setVisibleOnAllWorkspaces(true, { visibleOnAllFullScreens: true });
  }
  overlayWindow.setAlwaysOnTop(true, "screen-saver");
  overlayWindow.setIgnoreMouseEvents(true, { forward: true });
  overlayWindow.setContentProtection(true);
  overlayWindow.loadFile(path.join(__dirname, "overlay.html"));
}

function createHudWindow() {
  const display = screen.getPrimaryDisplay();
  const wa = display.workArea;
  const x = Math.round(wa.x + (wa.width - HUD_INIT_W) / 2);
  const y = Math.round(wa.y + wa.height - HUD_INIT_H - 18);

  hudWindow = new BrowserWindow({
    x,
    y,
    width: HUD_INIT_W,
    height: HUD_INIT_H,
    transparent: true,
    backgroundColor: "#00000000",
    frame: false,
    thickFrame: false,
    roundedCorners: false,
    alwaysOnTop: true,
    resizable: false,
    hasShadow: false,
    skipTaskbar: false,
    icon: fs.existsSync(ICON_PATH) ? ICON_PATH : undefined,
    title: "Freefall",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      backgroundThrottling: false,
    },
  });

  if (IS_MAC) {
    hudWindow.setVisibleOnAllWorkspaces(true, { visibleOnAllFullScreens: true });
    hudWindow.setAlwaysOnTop(true, "floating");
  } else {
    hudWindow.setAlwaysOnTop(true, "screen-saver");
  }
  hudWindow.setContentProtection(true);
  hudWindow.loadFile(path.join(__dirname, "hud.html"));
}

function getPermissionsState() {
  const accessibility = IS_MAC ? systemPreferences.isTrustedAccessibilityClient(false) : true;
  const microphone = IS_MAC ? systemPreferences.getMediaAccessStatus("microphone") : "granted";
  const screenPerm = IS_MAC ? systemPreferences.getMediaAccessStatus("screen") : "granted";
  return {
    platform: process.platform,
    accessibility,
    microphone,
    screen: screenPerm,
  };
}

ipcMain.handle("get-permissions", () => getPermissionsState());

ipcMain.handle("request-permission", async (_ev, kind) => {
  if (!IS_MAC) return getPermissionsState();
  if (kind === "microphone") {
    await systemPreferences.askForMediaAccess("microphone");
  } else if (kind === "accessibility") {
    systemPreferences.isTrustedAccessibilityClient(true);
    await shell.openExternal("x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility");
  } else if (kind === "screen") {
    await shell.openExternal("x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture");
  }
  return getPermissionsState();
});

ipcMain.handle("set-hud-size", (_ev, dims) => {
  if (!hudWindow || hudWindow.isDestroyed()) return;
  const w = Math.max(160, Math.min(520, Math.round(Number(dims && dims.width) || HUD_INIT_W)));
  const h = Math.max(56, Math.min(480, Math.round(Number(dims && dims.height) || HUD_INIT_H)));
  const bounds = hudWindow.getBounds();
  const centerX = bounds.x + bounds.width / 2;
  const bottomY = bounds.y + bounds.height;
  hudWindow.setBounds(
    {
      x: Math.round(centerX - w / 2),
      y: Math.round(bottomY - h),
      width: w,
      height: h,
    },
    true
  );
});

ipcMain.handle("set-hud-height", (_ev, targetH) => {
  if (!hudWindow || hudWindow.isDestroyed()) return;
  const h = Math.max(56, Math.min(480, Math.round(Number(targetH) || HUD_INIT_H)));
  const bounds = hudWindow.getBounds();
  const bottomY = bounds.y + bounds.height;
  hudWindow.setBounds({ x: bounds.x, y: bottomY - h, width: bounds.width, height: h }, true);
});

ipcMain.handle("set-hud-passthrough", (_ev, ignore) => {
  if (!hudWindow || hudWindow.isDestroyed()) return;
  hudWindow.setIgnoreMouseEvents(Boolean(ignore));
});

ipcMain.handle("set-stream-visible", (_ev, visible) => {
  const protect = !Boolean(visible);
  if (hudWindow && !hudWindow.isDestroyed()) {
    hudWindow.setContentProtection(protect);
  }
  if (overlayWindow && !overlayWindow.isDestroyed()) {
    overlayWindow.setContentProtection(protect);
  }
  return { visible: Boolean(visible) };
});

app.whenReady().then(async () => {
  session.defaultSession.setPermissionCheckHandler((_wc, permission) => {
    if (permission === "media" || permission === "audioCapture") return true;
    return true;
  });
  session.defaultSession.setPermissionRequestHandler((_wc, permission, callback) => {
    callback(permission === "media" || permission === "audioCapture" || true);
  });
  if (IS_MAC && app.dock && fs.existsSync(ICON_PATH)) {
    app.dock.setIcon(ICON_PATH);
  }
  await ensureBackendRunning();
  createOverlayWindow();
  createHudWindow();

  const okMic = globalShortcut.register("Alt+Space", () => {
    if (hudWindow && !hudWindow.isDestroyed()) {
      hudWindow.webContents.send("shortcut-toggle-mic");
    }
  });
  if (!okMic) {
    console.warn("[main] Failed to register global shortcut Alt+Space");
  }

  globalShortcut.register("CommandOrControl+Shift+.", () => {
    if (hudWindow && !hudWindow.isDestroyed()) {
      hudWindow.webContents.send("shortcut-emergency-stop");
    }
  });
});

app.on("will-quit", () => {
  globalShortcut.unregisterAll();
  if (ownsBackend && backendProc && !backendProc.killed) {
    backendProc.kill("SIGTERM");
  }
});

app.on("window-all-closed", () => {
  app.quit();
});
