// Starts and stops the FastAPI backend. There is no database server: the backend reads the
// Pokémon data from reference.db (shipped read-only in the install folder) and keeps this
// person's chats and settings in user.db, which it creates or migrates itself on startup.
//
// Everything the app writes lives in Electron's per-user data folder (Windows: %APPDATA%\Pokebot;
// macOS: ~/Library/Application Support/Pokebot):
//   user.db       chats, tool calls, settings (SQLite)
//   backups/      a copy of user.db taken before each migration
//   logs/         desktop.log (startup timings), backend.log
// API keys stay in the OS credential store (Windows Credential Manager, macOS Keychain) through
// the backend's keyring, never in these files.
"use strict";

const { app } = require("electron");
const { spawn } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const nodeNet = require("node:net");
const path = require("node:path");

const RES = app.isPackaged ? process.resourcesPath : path.join(__dirname, "..", "resources");
const WINDOWS = process.platform === "win32";
// uv's standalone CPython: python.exe at its top on Windows, bin/python3 on macOS.
const PYTHON = WINDOWS ? path.join(RES, "python", "python.exe") : path.join(RES, "python", "bin", "python3");
const BACKEND = path.join(RES, "backend");
const REFERENCE_DB = path.join(RES, "data", "reference.db");

function logsDir() {
  const logs = path.join(app.getPath("userData"), "logs");
  fs.mkdirSync(logs, { recursive: true });
  return logs;
}

function log(message) {
  const line = `${new Date().toISOString()} ${message}\n`;
  fs.appendFileSync(path.join(logsDir(), "desktop.log"), line);
  if (!app.isPackaged) process.stdout.write(line);
}

/** Only what Python needs from the environment, not the user's own variables: an
 * ANTHROPIC_API_KEY, PYTHONPATH or HF_* set there must not leak into or redirect the app. */
function backendEnv(extra) {
  const keep = WINDOWS
    ? ["SystemRoot", "SYSTEMROOT", "windir", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "COMPUTERNAME", "USERNAME", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE"]
    : ["HOME", "USER", "LOGNAME", "TMPDIR", "LANG"]; // HOME and USER: the Keychain is this user's
  const env = {};
  for (const key of keep) if (process.env[key]) env[key] = process.env[key];
  env.PATH = WINDOWS
    ? [path.dirname(PYTHON), path.join(process.env.SystemRoot ?? "C:\\Windows", "System32")].join(";")
    : [path.dirname(PYTHON), "/usr/bin", "/bin"].join(":");
  return {
    ...env,
    PYTHONNOUSERSITE: "1",
    PYTHONUTF8: "1",
    PYTHONDONTWRITEBYTECODE: "1", // the install folder is read-only to the app; bytecode ships precompiled
    HF_HUB_OFFLINE: "1", // the embedding model ships with the app; nothing downloads at runtime
    HF_HUB_DISABLE_TELEMETRY: "1",
    ...extra,
  };
}

function freePort() {
  return new Promise((resolve, reject) => {
    const server = nodeNet.createServer();
    server.unref();
    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

class Services {
  constructor() {
    this.backend = null;
    this.apiPort = null;
    this.token = crypto.randomBytes(32).toString("base64url"); // new every launch, never on disk
  }

  async start() {
    if (!fs.existsSync(REFERENCE_DB)) throw new Error(`The Pokémon data is missing from the install (${REFERENCE_DB}).`);
    this.apiPort = await freePort();
    const started = performance.now();
    await this.startBackend(
      backendEnv({
        REFERENCE_DB,
        USER_DB: path.join(app.getPath("userData"), "user.db"),
        FRONTEND_ORIGIN: "app://pokebot",
        DESKTOP_API_TOKEN: this.token,
      }),
    );
    log(`backend ready: ${Math.round(performance.now() - started)} ms`);
  }

  startBackend(env) {
    const out = fs.openSync(path.join(logsDir(), "backend.log"), "a");
    this.backend = spawn(PYTHON, ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", String(this.apiPort), "--no-access-log"], {
      cwd: BACKEND,
      env,
      windowsHide: true,
      // stdin stays open for the backend's lifetime: when this app ends, even killed, the pipe
      // closes and the backend exits (app/main.py, _exit_with_desktop_app).
      stdio: ["pipe", out, out],
    });
    let exited = null;
    this.backend.on("exit", (code) => {
      exited = code;
      log(`backend exited with ${code}`);
    });
    return new Promise((resolve, reject) => {
      const deadline = Date.now() + 90_000;
      const poll = async () => {
        if (exited !== null) return reject(new Error(`The backend stopped during startup (exit ${exited}). See backend.log.`));
        try {
          const res = await fetch(`http://127.0.0.1:${this.apiPort}/health`, { headers: { "x-pka-token": this.token } });
          if (res.ok) return resolve();
        } catch {
          // not listening yet
        }
        if (Date.now() > deadline) return reject(new Error("The backend didn't start within 90 s. See backend.log."));
        setTimeout(poll, 250);
      };
      poll();
    });
  }

  async stop() {
    if (this.backend && this.backend.exitCode === null) this.backend.kill();
  }
}

module.exports = { Services, log, RES };
