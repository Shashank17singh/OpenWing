import { app, BrowserWindow, desktopCapturer, dialog, globalShortcut, ipcMain, screen } from "electron";
import { ChildProcess, spawn } from "child_process";
import crypto from "crypto";
import path from "path";
import fs from "fs";

let mainWindow: BrowserWindow | null = null;
let backendProcess: ChildProcess | null = null;
let stealthEnabled = true;
let clickThroughEnabled = false;
let hudModeEnabled = false;
const sessionToken = crypto.randomBytes(24).toString("hex");

function resolvePythonExecutable(): string {
  if (process.env.OPENWING_PYTHON) {
    return process.env.OPENWING_PYTHON;
  }
  const backendDir = app.isPackaged
    ? path.join(process.resourcesPath, "backend")
    : path.resolve(__dirname, "..", "..", "backend");
  const winVenv = path.join(backendDir, ".venv", "Scripts", "python.exe");
  const unixVenv = path.join(backendDir, ".venv", "bin", "python");

  if (process.platform === "win32" && fs.existsSync(winVenv)) {
    return winVenv;
  }
  if (fs.existsSync(unixVenv)) {
    return unixVenv;
  }
  return process.platform === "win32" ? "python" : "python3";
}

function startBackend(): void {
  const backendDir = app.isPackaged
    ? path.join(process.resourcesPath, "backend")
    : path.resolve(__dirname, "..", "..", "backend");

  const bundledExe = path.join(
    backendDir,
    process.platform === "win32" ? "openwing-backend.exe" : "openwing-backend"
  );

  let cmd: string;
  let args: string[];
  if (fs.existsSync(bundledExe)) {
    cmd = bundledExe;
    args = [];
  } else {
    const serverScript = path.join(backendDir, "server.py");
    if (!fs.existsSync(serverScript)) {
      console.warn("Backend server.py not found at:", serverScript);
      return;
    }
    cmd = resolvePythonExecutable();
    args = [serverScript];
  }

  const child = spawn(cmd, args, {
    cwd: backendDir,
    stdio: ["ignore", "pipe", "pipe"],
    env: {
      ...process.env,
      OPENWING_TOKEN: sessionToken,
    },
  });
  backendProcess = child;

  child.stdout?.on("data", (data) => {
    console.log(`[backend] ${data.toString().trim()}`);
  });
  child.stderr?.on("data", (data) => {
    console.error(`[backend] ${data.toString().trim()}`);
  });
  child.on("error", (error) => {
    console.error("Could not start OpenWing backend:", error);
    if (backendProcess === child) {
      backendProcess = null;
      dialog.showErrorBox("OpenWing backend could not start", error.message);
    }
  });
  child.on("exit", (code, signal) => {
    console.log(`Backend exited with code ${code}`);
    if (backendProcess !== child) return;
    backendProcess = null;
    const reason = signal ? "signal " + signal : "code " + code;
    dialog.showErrorBox("OpenWing backend stopped", "Backend exited unexpectedly with " + reason + ". Restart OpenWing to reconnect.");
  });
}

function stopBackend(): void {
  if (backendProcess) {
    const child = backendProcess;
    backendProcess = null;
    child.kill();
  }
}

function createWindow(): void {
  mainWindow = new BrowserWindow({
    width: 920,
    height: 640,
    minWidth: 340,
    minHeight: 320,
    icon: path.join(__dirname, "..", "build", "openwing-wing-v4.ico"),
    frame: false,
    transparent: false,
    opacity: 0.94,
    backgroundColor: "#0b0f17",
    alwaysOnTop: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  // Hide from screen share / capture by default (Windows & macOS)
  mainWindow.setContentProtection(stealthEnabled);

  const devUrl = process.env.VITE_DEV_SERVER_URL || "http://localhost:5173";
  if (!app.isPackaged && process.env.NODE_ENV !== "production") {
    mainWindow.loadURL(devUrl).catch(() => {
      mainWindow?.loadFile(path.join(__dirname, "..", "dist", "index.html"));
    });
  } else {
    mainWindow.loadFile(path.join(__dirname, "..", "dist", "index.html"));
  }

  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

function registerShortcuts(): void {
  globalShortcut.register("CommandOrControl+Shift+H", () => {
    if (!mainWindow) return;
    if (mainWindow.isVisible()) {
      mainWindow.hide();
    } else {
      mainWindow.showInactive();
    }
  });

  globalShortcut.register("CommandOrControl+Shift+S", () => {
    if (!mainWindow) return;
    stealthEnabled = !stealthEnabled;
    mainWindow.setContentProtection(stealthEnabled);
    mainWindow.webContents.send("openwing:shortcut", {
      action: "stealth-toggled",
      stealth: stealthEnabled,
    });
  });

  globalShortcut.register("CommandOrControl+Shift+Space", () => {
    mainWindow?.webContents.send("openwing:shortcut", {
      action: "trigger-answer",
    });
  });

  globalShortcut.register("CommandOrControl+Shift+M", () => {
    mainWindow?.webContents.send("openwing:shortcut", {
      action: "toggle-listening",
    });
  });

  globalShortcut.register("CommandOrControl+Shift+X", () => {
    mainWindow?.webContents.send("openwing:shortcut", {
      action: "solve-screen",
    });
  });

  globalShortcut.register("CommandOrControl+Shift+T", () => {
    if (!mainWindow) return;
    clickThroughEnabled = !clickThroughEnabled;
    mainWindow.setIgnoreMouseEvents(clickThroughEnabled, { forward: true });
    mainWindow.webContents.send("openwing:shortcut", {
      action: "click-through-toggled",
      clickThrough: clickThroughEnabled,
    });
  });
}

ipcMain.handle("openwing:get-auth-token", () => {
  return sessionToken;
});

ipcMain.handle("openwing:capture-screen", async () => {
  const primary = screen.getPrimaryDisplay();
  const width = Math.min(1920, primary.size.width || 1920);
  const height = Math.min(1080, primary.size.height || 1080);
  const sources = await desktopCapturer.getSources({
    types: ["screen"],
    thumbnailSize: { width, height },
  });
  const primarySource = sources.find((source) => source.display_id === String(primary.id));
  const onlyDisplay = screen.getAllDisplays().length === 1 && sources.length === 1;
  const source = primarySource ?? (onlyDisplay && !sources[0].display_id ? sources[0] : undefined);
  if (!source || source.thumbnail.isEmpty()) {
    throw new Error("The primary display could not be captured.");
  }
  const pngBuffer = source.thumbnail.toPNG();
  return pngBuffer.toString("base64");
});

ipcMain.handle("openwing:set-stealth", (_event, enabled: boolean) => {
  stealthEnabled = Boolean(enabled);
  mainWindow?.setContentProtection(stealthEnabled);
  return stealthEnabled;
});

ipcMain.handle("openwing:set-click-through", (_event, enabled: boolean) => {
  clickThroughEnabled = Boolean(enabled);
  mainWindow?.setIgnoreMouseEvents(clickThroughEnabled, { forward: true });
  return clickThroughEnabled;
});

ipcMain.handle("openwing:set-hud-mode", (_event, enabled: boolean) => {
  hudModeEnabled = Boolean(enabled);
  if (mainWindow) {
    if (hudModeEnabled) {
      mainWindow.setSize(420, 480, true);
    } else {
      mainWindow.setSize(920, 640, true);
    }
  }
  return hudModeEnabled;
});

ipcMain.handle("openwing:set-always-on-top", (_event, enabled: boolean) => {
  mainWindow?.setAlwaysOnTop(Boolean(enabled));
  return Boolean(enabled);
});

ipcMain.handle("openwing:set-opacity", (_event, opacity: number) => {
  const clamped = Math.min(1, Math.max(0.35, Number(opacity) || 1));
  mainWindow?.setOpacity(clamped);
  return clamped;
});

ipcMain.handle("openwing:window-minimize", () => {
  mainWindow?.minimize();
});

ipcMain.handle("openwing:window-close", () => {
  mainWindow?.close();
});

function showAppWindow(): void {
  if (!mainWindow) {
    if (app.isReady()) createWindow();
    return;
  }
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", showAppWindow);
  app.on("activate", showAppWindow);
  app.whenReady().then(() => {
    startBackend();
    if (!mainWindow) createWindow();
    registerShortcuts();
  });

  app.on("will-quit", () => {
    globalShortcut.unregisterAll();
    stopBackend();
  });
  app.on("window-all-closed", () => {
    if (process.platform !== "darwin") app.quit();
  });
}
