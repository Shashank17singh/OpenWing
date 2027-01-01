const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function loadMain(electron, extra = "", spawn) {
  const main = path.resolve(__dirname, "../dist-electron/main.js");
  const context = {
    __dirname: path.dirname(main),
    exports: {},
    process,
    console: { error() {}, log() {} },
    require(name) {
      if (name === "electron") return electron;
      if (name === "child_process" && spawn) return { spawn };
      return require(name);
    },
  };
  vm.runInNewContext(fs.readFileSync(main, "utf8") + extra, context);
}

test("a backend spawn failure reports an error without crashing", () => {
  const child = new EventEmitter();
  const dialogs = [];
  loadMain({
    app: { isPackaged: false, requestSingleInstanceLock: () => true, whenReady: () => new Promise(() => {}), on() {} },
    dialog: { showErrorBox: (...args) => dialogs.push(args) },
    ipcMain: { handle() {} },
  }, "\nstartBackend();", () => child);
  const error = Object.assign(new Error("Python executable missing"), { code: "ENOENT" });
  assert.doesNotThrow(() => child.emit("error", error));
  assert.match(dialogs[0][1], /Python executable missing/);
});

test("screen capture selects the primary display by ID", async () => {
  const handlers = new Map();
  const primary = { id: 42, size: { width: 1440, height: 900 } };
  const secondary = { id: 7, size: { width: 1920, height: 1080 } };
  const source = (display, name) => ({
    display_id: String(display.id),
    thumbnail: { isEmpty: () => false, toPNG: () => Buffer.from(name) },
  });
  loadMain({
    app: { requestSingleInstanceLock: () => true, whenReady: () => new Promise(() => {}), on() {} },
    ipcMain: { handle: (name, handler) => handlers.set(name, handler) },
    screen: { getPrimaryDisplay: () => primary, getAllDisplays: () => [primary, secondary] },
    desktopCapturer: { getSources: async () => [source(secondary, "secondary"), source(primary, "primary")] },
  });
  const screenshot = await handlers.get("openwing:capture-screen")();
  assert.equal(Buffer.from(screenshot, "base64").toString(), "primary");
});

test("a second instance quits before starting its backend", () => {
  let quit = 0;
  let startup = 0;
  loadMain({
    app: {
      requestSingleInstanceLock: () => false,
      quit: () => quit++,
      whenReady: () => {
        startup++;
        return new Promise(() => {});
      },
      on() {},
    },
    ipcMain: { handle() {} },
  });
  assert.equal(quit, 1);
  assert.equal(startup, 0);
});

test("local desktop installer commands use a frozen backend", () => {
  const manifest = require("../package.json");
  assert.match(manifest.scripts["dist:win"], /package-desktop\.cjs win$/);
  assert.match(manifest.scripts["dist:mac"], /package-desktop\.cjs mac$/);
  assert.deepEqual(manifest.build.extraResources, [
    { from: "bundled-backend/openwing-backend", to: "backend" },
  ]);
});

test("only unexpected backend exits report errors", () => {
  const dialogs = [];
  const child = new EventEmitter();
  child.kill = () => child.emit("exit", 1);
  loadMain({
    app: { isPackaged: false, requestSingleInstanceLock: () => true, whenReady: () => new Promise(() => {}), on() {} },
    dialog: { showErrorBox: (...args) => dialogs.push(args) },
    ipcMain: { handle() {} },
  }, "\nstartBackend(); stopBackend(); startBackend();", () => child);
  assert.equal(dialogs.length, 0);
  child.emit("exit", 1);
  assert.equal(dialogs.length, 1);
  assert.match(dialogs[0][1], /code 1/);
});
