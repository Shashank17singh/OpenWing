const { spawnSync } = require("node:child_process");
const { existsSync, mkdirSync } = require("node:fs");
const path = require("node:path");

const appDir = path.resolve(__dirname, "..");
const backendDir = path.resolve(appDir, "../backend");
const target = process.argv[2];
const hosts = { win: "win32", mac: "darwin" };

function run(command, args, cwd) {
  const result = spawnSync(command, args, { cwd, stdio: "inherit" });
  if (result.error) throw result.error;
  if (result.status !== 0) {
    throw new Error(`${path.basename(command)} failed (${result.signal || result.status}).`);
  }
}

function main() {
  if (!Object.hasOwn(hosts, target) || hosts[target] !== process.platform) {
    throw new Error("Build Windows installers on Windows and macOS installers on macOS.");
  }

  const win = target === "win";
  const venvPython = path.join(backendDir, ".venv", win ? "Scripts/python.exe" : "bin/python");
  const python = process.env.OPENWING_PYTHON ||
    (existsSync(venvPython) ? venvPython : (win ? "python" : "python3"));
  const bundleDir = path.join(appDir, "bundled-backend");
  const workDir = path.join(bundleDir, ".pyinstaller");
  mkdirSync(workDir, { recursive: true });
  const bundle = "openwing-backend";
  const runner = win ? `${bundle}.exe` : bundle;

  console.log("Building standalone OpenWing backend...");
  run(python, [
    "-m", "PyInstaller", "--noconfirm", "--onedir", "--name", bundle,
    "--distpath", bundleDir, "--workpath", workDir, "--specpath", workDir,
    "--collect-all", "faster_whisper", "--collect-all", "ctranslate2",
    "--hidden-import", "uvicorn.logging",
    "--hidden-import", "uvicorn.loops.auto",
    "--hidden-import", "uvicorn.protocols.http.auto",
    "--hidden-import", "uvicorn.protocols.websockets.auto",
    "--hidden-import", "uvicorn.lifespan.on",
    "server.py",
  ], backendDir);
  if (!existsSync(path.join(bundleDir, bundle, runner))) {
    throw new Error("PyInstaller finished without creating the backend executable.");
  }

  const electronDist = path.join(path.dirname(require.resolve("electron/package.json")), "dist");
  run(process.execPath, [
    require.resolve("electron-builder/cli.js"), `--${target}`,
    "--publish", "never", `--config.electronDist=${electronDist}`,
  ], appDir);
  console.log("OpenWing installer build passed.");
}

try {
  main();
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
