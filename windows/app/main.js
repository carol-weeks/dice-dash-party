// Primary owners: Carol Weeks and Joshua Hildebrand. GNU AGPL v3 or later.
// Dice Dash Party for Windows: shows the app from www/ (the same app as the phone version) in a window
// that NVDA, JAWS and Narrator can read. It offers the app what the phone app offers (AppNative):
// speech with the Windows voices, the screen reader check, sharing to the clipboard, opening web
// links in the browser, keeping the computer awake, and fetching a library from the web.
"use strict";
const { app, BrowserWindow, Menu, ipcMain, session, shell, clipboard, powerSaveBlocker } = require("electron");
const path = require("path");
const https = require("https");
app.commandLine.appendSwitch("autoplay-policy", "no-user-gesture-required");
if (!app.requestSingleInstanceLock()) app.quit();
let win = null, awake = null;
app.on("second-instance", () => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } });
ipcMain.on("reader", e => { e.returnValue = app.accessibilitySupportEnabled; });
ipcMain.on("copy", (_e, text) => clipboard.writeText(String(text)));
ipcMain.on("open", (_e, url) => { if (/^https?:\/\//i.test(String(url))) shell.openExternal(String(url)); });
ipcMain.on("awake", (_e, on) => {
  if (on && awake === null) awake = powerSaveBlocker.start("prevent-display-sleep");
  if (!on && awake !== null) { powerSaveBlocker.stop(awake); awake = null; }
});
function callPage(fn, ...args) {
  if (win) win.webContents.executeJavaScript(`typeof window.${fn} === "function" && window.${fn}(${args.map(a => JSON.stringify(a)).join(",")})`).catch(() => {});
}
ipcMain.on("spoken", (_e, id) => callPage("lampSpeechDone", id));
ipcMain.on("fetch", (_e, url) => {
  if (!/^https:\/\//i.test(String(url))) return callPage("gotLibrary", "Only https addresses can be opened.", null);
  const get = (u, hops) => https.get(u, { headers: { "User-Agent": "dice-dash-party-windows" } }, res => {
    if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location && hops < 5) { res.resume(); return get(new URL(res.headers.location, u).toString(), hops + 1); }
    if (res.statusCode !== 200) { res.resume(); return callPage("gotLibrary", `The library could not be opened (error ${res.statusCode}).`, null); }
    let body = ""; res.setEncoding("utf8"); res.on("data", c => { body += c; if (body.length > 20e6) res.destroy(); });
    res.on("end", () => callPage("gotLibrary", null, body));
  }).on("error", e => callPage("gotLibrary", "The library could not be opened: " + e.message, null));
  get(String(url), 0);
});
app.whenReady().then(() => {
  // The app itself only ever loads its own files; web addresses go to the browser.
  session.defaultSession.webRequest.onBeforeRequest((d, done) => done({ cancel: !/^(file|blob|data|devtools):/.test(d.url) }));
  session.defaultSession.setPermissionRequestHandler((_w, _p, done) => done(false));
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: "&File", submenu: [{ role: "quit", label: "E&xit" }] },
    { role: "editMenu" },
    { label: "&View", submenu: [{ role: "zoomIn" }, { role: "zoomOut" }, { role: "resetZoom" }, { role: "togglefullscreen" }] }
  ]));
  win = new BrowserWindow({ width: 1000, height: 800, title: "Dice Dash Party", icon: path.join(__dirname, "icon.ico"),
    webPreferences: { preload: path.join(__dirname, "preload.js"), sandbox: true, contextIsolation: true, nodeIntegration: false } });
  win.webContents.setWindowOpenHandler(d => { if (/^https?:/i.test(d.url)) shell.openExternal(d.url); return { action: "deny" }; });
  win.webContents.on("will-navigate", (e, url) => { if (!url.startsWith("file:")) { e.preventDefault(); if (/^https?:/i.test(url)) shell.openExternal(url); } });
  // Escape and Alt+Left go back inside the app, as the phone's Back button does.
  win.webContents.on("before-input-event", (e, input) => {
    if (input.type === "keyDown" && (input.key === "BrowserBack" || (input.alt && input.key === "ArrowLeft"))) {
      win.webContents.executeJavaScript("typeof window.appBack === 'function' && window.appBack()").catch(() => {});
    }
  });
  win.loadFile(path.join(__dirname, "www", "index.html"));
});
app.on("window-all-closed", () => app.quit());
