// Pokebot desktop: one window over the static Next.js export, with the app's own FastAPI backend
// (on SQLite files) running for as long as the window is open. See docs/architecture/adr-002-desktop-packaging.md.
"use strict";

const { app, BrowserWindow, Menu, dialog, session, shell } = require("electron");
const path = require("node:path");

const appProtocol = require("./app-protocol");

// Squirrel.Windows runs the app with --squirrel-* flags while installing/updating/uninstalling to
// create or remove shortcuts; it must quit straight after.
if (require("electron-squirrel-startup")) {
  app.quit();
} else if (!app.requestSingleInstanceLock()) {
  app.quit(); // a second copy would start a second backend writing the same user.db
} else {
  main();
}

/** External links open in the user's browser, and only plain https ones (checklist #15). */
function openExternal(raw) {
  try {
    const url = new URL(raw);
    if (url.protocol === "https:") shell.openExternal(url.toString());
  } catch {
    // not a URL: ignore
  }
}

function isAppUrl(raw) {
  try {
    const url = new URL(raw);
    return url.protocol === `${appProtocol.SCHEME}:` && url.host === appProtocol.HOST;
  } catch {
    return false;
  }
}

function lockDown() {
  // Checklist #5: Electron grants every permission by default. Pokebot needs none of the
  // prompts (camera, microphone, location, notifications…), only writing to the clipboard.
  const allowed = new Set(["clipboard-sanitized-write"]);
  session.defaultSession.setPermissionRequestHandler((_wc, permission, callback) => callback(allowed.has(permission)));
  session.defaultSession.setPermissionCheckHandler((_wc, permission) => allowed.has(permission));

  app.on("web-contents-created", (_event, contents) => {
    // Checklist #13 and #14: stay on app://pokebot; anything else is a link for the browser.
    contents.on("will-navigate", (event, url) => {
      if (!isAppUrl(url)) {
        event.preventDefault();
        openExternal(url);
      }
    });
    contents.on("will-redirect", (event, url) => {
      if (!isAppUrl(url)) event.preventDefault();
    });
    contents.setWindowOpenHandler(({ url }) => {
      openExternal(url);
      return { action: "deny" };
    });
    contents.on("will-attach-webview", (event) => event.preventDefault()); // checklist #12
  });
}

function createWindow() {
  return new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 900,
    minHeight: 600,
    backgroundColor: "#04060F", // the shell's chassis colour, so resizing never flashes white
    title: "Pokebot",
    // Window and taskbar icon. The installed exe carries it too, but the zip build and
    // `pnpm start` would otherwise show Electron's.
    icon: path.join(__dirname, "..", "assets", "pokebot.ico"),
    autoHideMenuBar: true,
    // No OS title bar: the app's nav is the title bar, and the OS draws its own window buttons
    // over it, so resize, Snap and double-click still work and the page needs no IPC to control
    // the window. Windows/Linux: minimize / maximize / close over the nav's right end.
    // macOS: the traffic lights at its left end, centred in the 56px nav (globals.css leaves
    // room for them via data-platform="mac").
    titleBarStyle: "hidden",
    ...(process.platform === "darwin"
      ? { trafficLightPosition: { x: 18, y: 21 } }
      : { titleBarOverlay: { color: "#00000000", symbolColor: "#8A90B8", height: 56 } }),
    webPreferences: {
      // Checklist #2–4, #6, #8–10. No preload: the page needs nothing from Electron or Node.
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      nodeIntegrationInWorker: false,
      webSecurity: true,
      allowRunningInsecureContent: false,
      experimentalFeatures: false,
      webviewTag: false,
      spellcheck: false,
      // F7: no DevTools in an installed build, even if something asks for them. `pnpm start`
      // (unpackaged) keeps them for development.
      devTools: !app.isPackaged,
    },
  });
}

/**
 * F7: an installed build has no default menu. Hidden or not, it carries the accelerators for
 * DevTools (Ctrl+Shift+I), reload (Ctrl+R / F5) and zoom. macOS keeps only the app and Edit
 * menus, because Cmd+C/V/X/A/Z work through the Edit menu there; Windows and Linux need none.
 */
function releaseMenu() {
  if (!app.isPackaged) return; // development keeps Electron's default menu
  Menu.setApplicationMenu(
    process.platform === "darwin" ? Menu.buildFromTemplate([{ role: "appMenu" }, { role: "editMenu" }]) : null,
  );
}

/** F11 toggles full screen on Windows/Linux (the hidden menu bar no longer provides it). macOS
 * keeps its own: the green traffic light, Ctrl+Cmd+F and Fn+F from the app menu. */
function fullScreenKey(window) {
  if (process.platform === "darwin") return;
  window.webContents.on("before-input-event", (event, input) => {
    if (input.type === "keyDown" && input.key === "F11") {
      event.preventDefault();
      window.setFullScreen(!window.isFullScreen());
    }
  });
}

function main() {
  const { Services, log, RES } = require("./services");
  const services = new Services();

  appProtocol.register();
  app.setAppUserModelId("com.squirrel.Pokebot.pokebot");

  let window = null;
  app.on("second-instance", () => {
    if (window) {
      if (window.isMinimized()) window.restore();
      window.focus();
    }
  });

  app.whenReady().then(async () => {
    const started = performance.now();
    lockDown();
    releaseMenu();
    appProtocol.handle({ frontendDir: path.join(RES, "frontend"), services });
    window = createWindow();
    fullScreenKey(window);
    window.loadURL(`${appProtocol.ORIGIN}/starting`);
    try {
      await services.start();
    } catch (err) {
      log(`startup failed: ${err.stack ?? err}`);
      dialog.showErrorBox("Pokebot couldn't start", `${err.message}\n\nLogs: ${path.join(app.getPath("userData"), "logs")}`);
      await services.stop();
      app.exit(1);
      return;
    }
    window.webContents.once("did-finish-load", () => log(`window ready: ${Math.round(performance.now() - started)} ms after launch`));
    window.loadURL(`${appProtocol.ORIGIN}/`);
  });

  app.on("window-all-closed", () => app.quit());

  // Stop the backend before exiting, so user.db is closed cleanly.
  let stopping = false;
  app.on("will-quit", (event) => {
    if (stopping) return;
    stopping = true;
    event.preventDefault();
    services.stop().finally(() => app.exit(0));
  });
}
