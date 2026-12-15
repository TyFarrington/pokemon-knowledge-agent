const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const { FusesPlugin } = require("@electron-forge/plugin-fuses");
const { FuseV1Options, FuseVersion } = require("@electron/fuses");

// Windows signing, opt in: set POKEBOT_SIGN_SHA1 to the thumbprint of a code-signing certificate
// in your "Personal" certificate store (docs/development/code-signing.md). signtool uses the key
// where it lives, so no key file or password is ever on disk or in this repo. Unset: unsigned.
const signSha1 = process.env.POKEBOT_SIGN_SHA1?.replace(/\s/g, "");
const windowsSign = signSha1 && {
  signWithParams: ["/sha1", signSha1],
  hashes: ["sha256"],
  timestampServer: "http://timestamp.digicert.com", // the signature stays checkable after expiry
};
// macOS signing, opt in: set POKEBOT_SIGN_IDENTITY to the name of a code-signing certificate in
// one of your keychains. A self-signed one isn't "trusted", hence no identity validation; and no
// hardened runtime, which would refuse the bundled Python's libraries without an Apple team ID.
// Unset: the fuses plugin signs ad hoc, as before. Gatekeeper treats both the same.
const signIdentity = process.env.POKEBOT_SIGN_IDENTITY;
// osx-sign signs every non-text file on its own: with the bundled Python that's ~20,000 .pyc,
// fonts and models, each a timestamp request. Only Mach-O code needs its own signature; the app's
// seal (CodeResources) still covers every other file, so changing one still breaks the signature.
const MACH_O = new Set(["feedface", "feedfacf", "cefaedfe", "cffaedfe", "cafebabe", "bebafeca"]);
function notMachO(file) {
  try {
    if (!fs.statSync(file).isFile()) return false; // bundles (.app, .framework) are still signed
    const fd = fs.openSync(file, "r");
    const magic = Buffer.alloc(4);
    fs.readSync(fd, magic, 0, 4, 0);
    fs.closeSync(fd);
    return !MACH_O.has(magic.toString("hex"));
  } catch {
    return false;
  }
}
const osxSign = signIdentity && {
  identity: signIdentity,
  identityValidation: false,
  ignore: notMachO,
  optionsForFile: () => ({ hardenedRuntime: false }),
};
/** electron-packager reports a failed osx-sign as a warning and carries on with an ad hoc
 * signature. So a signed build checks its result, and stops unless the identity really signed it. */
function checkMacSignature(app) {
  const verify = spawnSync("codesign", ["--verify", "--deep", "--strict", app], { encoding: "utf8" });
  if (verify.status !== 0) throw new Error(`${app} isn't validly signed:\n${verify.stderr}`);
  const details = spawnSync("codesign", ["-dvv", app], { encoding: "utf8" }).stderr;
  if (!details.split("\n").includes(`Authority=${signIdentity}`)) {
    throw new Error(`${app} isn't signed by "${signIdentity}":\n${details}`);
  }
}

module.exports = {
  packagerConfig: {
    asar: true,
    executableName: "pokebot",
    // pokebot.ico on Windows (also the window, taskbar, desktop and Start Menu icon), pokebot.icns
    // on macOS (Finder and Dock).
    icon: "assets/pokebot",
    // Signs every .exe and .dll in the app, including the bundled Python's.
    ...(windowsSign && { windowsSign }),
    ...(osxSign && { osxSign }),
    // Copied next to app.asar (process.resourcesPath), outside the archive: Python runs them as
    // ordinary files. `pnpm stage` builds them.
    extraResource: [
      "resources/frontend",
      "resources/backend",
      "resources/python",
      "resources/data",
    ],
    // An allowlist: only the main-process code, package.json and runtime dependencies go into
    // app.asar, so a stray file in desktop/ (a .env, notes, logs) can never be packed by accident.
    // pnpm's bookkeeping in node_modules (.modules.yaml, .pnpm/) records the build machine's paths.
    ignore: (file) =>
      !(file === "" || file === "/package.json" || /^\/(src|node_modules)($|\/)/.test(file) || /^\/assets($|\/pokebot\.ico$)/.test(file)) ||
      /^\/node_modules\/\./.test(file),
  },
  makers: [
    {
      name: "@electron-forge/maker-squirrel",
      config: {
        name: "Pokebot",
        setupExe: "PokebotSetup.exe",
        setupIcon: "assets/pokebot.ico",
        loadingGif: "assets/installing.gif", // made by scripts/make-brand-assets.py
        // Signs PokebotSetup.exe and Squirrel's Update.exe with the same certificate. Squirrel's own
        // signtool, given the parameters directly: its `windowsSign` route breaks on a space in
        // the build folder's path (a user folder named like "First Last").
        ...(signSha1 && {
          signWithParams: `/sha1 ${signSha1} /fd sha256 /tr ${windowsSign.timestampServer} /td sha256`,
        }),
      },
    },
    // Windows: a zip of the unpacked app, next to the installer.
    { name: "@electron-forge/maker-zip", platforms: ["win32"] },
    // macOS: Pokebot.dmg (open, drag Pokebot to Applications). Signed with POKEBOT_SIGN_IDENTITY;
    // otherwise the fuses plugin signs it ad hoc, which Apple Silicon requires to run it.
    { name: "@electron-forge/maker-dmg", platforms: ["darwin"], config: { name: "Pokebot", icon: "assets/pokebot.icns" } },
  ],
  hooks: {
    postPackage: async (_config, { platform, outputPaths }) => {
      if (platform !== "darwin" || !signIdentity) return;
      for (const out of outputPaths) {
        for (const name of fs.readdirSync(out).filter((n) => n.endsWith(".app"))) checkMacSignature(path.join(out, name));
      }
    },
  },
  plugins: [
    // Electron security checklist #19: switch off what this app never uses.
    new FusesPlugin({
      version: FuseVersion.V1,
      [FuseV1Options.RunAsNode]: false,
      [FuseV1Options.EnableNodeOptionsEnvironmentVariable]: false,
      [FuseV1Options.EnableNodeCliInspectArguments]: false,
      [FuseV1Options.EnableCookieEncryption]: true,
      [FuseV1Options.EnableEmbeddedAsarIntegrityValidation]: true,
      [FuseV1Options.OnlyLoadAppFromAsar]: true,
      [FuseV1Options.GrantFileProtocolExtraPrivileges]: false,
    }),
  ],
};
