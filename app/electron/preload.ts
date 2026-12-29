import { contextBridge, ipcRenderer } from "electron";

export interface ShortcutPayload {
  action:
    | "stealth-toggled"
    | "trigger-answer"
    | "toggle-listening"
    | "solve-screen"
    | "click-through-toggled";
  stealth?: boolean;
  clickThrough?: boolean;
}

contextBridge.exposeInMainWorld("openwing", {
  getAuthToken: (): Promise<string> =>
    ipcRenderer.invoke("openwing:get-auth-token"),
  captureScreen: (): Promise<string> =>
    ipcRenderer.invoke("openwing:capture-screen"),
  setStealth: (enabled: boolean): Promise<boolean> =>
    ipcRenderer.invoke("openwing:set-stealth", enabled),
  setClickThrough: (enabled: boolean): Promise<boolean> =>
    ipcRenderer.invoke("openwing:set-click-through", enabled),
  setHudMode: (enabled: boolean): Promise<boolean> =>
    ipcRenderer.invoke("openwing:set-hud-mode", enabled),
  setAlwaysOnTop: (enabled: boolean): Promise<boolean> =>
    ipcRenderer.invoke("openwing:set-always-on-top", enabled),
  setOpacity: (opacity: number): Promise<number> =>
    ipcRenderer.invoke("openwing:set-opacity", opacity),
  minimizeWindow: (): Promise<void> =>
    ipcRenderer.invoke("openwing:window-minimize"),
  closeWindow: (): Promise<void> =>
    ipcRenderer.invoke("openwing:window-close"),
  onShortcut: (callback: (payload: ShortcutPayload) => void): (() => void) => {
    const handler = (_event: Electron.IpcRendererEvent, payload: ShortcutPayload) =>
      callback(payload);
    ipcRenderer.on("openwing:shortcut", handler);
    return () => ipcRenderer.removeListener("openwing:shortcut", handler);
  },
});
