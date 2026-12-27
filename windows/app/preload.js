// Primary owners: Carol Weeks and Joshua Hildebrand. GNU AGPL v3 or later.
// What the phone app offers the app (AppNative), the Windows way.
const { contextBridge, ipcRenderer } = require("electron");
function speakNow(text, rate, lang, id) {
  const u = new SpeechSynthesisUtterance(String(text == null ? "" : text));
  u.rate = Math.max(0.5, Math.min(2, Number(rate) || 1));
  if (lang) u.lang = String(lang);
  if (id !== undefined) { u.onend = () => ipcRenderer.send("spoken", id); u.onerror = () => ipcRenderer.send("spoken", id); }
  speechSynthesis.speak(u);
}
let live = null;
function announce(text) {
  // NVDA, JAWS and Narrator read this hidden live region.
  if (!live) {
    live = document.createElement("div");
    live.setAttribute("aria-live", "assertive");
    live.setAttribute("role", "status");
    live.style.cssText = "position:absolute;left:-10000px;width:1px;height:1px;overflow:hidden";
    document.body.appendChild(live);
  }
  live.textContent = "";
  setTimeout(() => { live.textContent = String(text); }, 30);
}
contextBridge.exposeInMainWorld("AppNative", {
  isScreenReaderOn: () => ipcRenderer.sendSync("reader"),
  speak: (text, rate, urgent) => { if (urgent !== false) speechSynthesis.cancel(); speakNow(text, rate); },
  speakId: (text, rate, id) => { speechSynthesis.cancel(); speakNow(text, rate, "", id); },
  speakLang: (text, rate, id, lang) => { speechSynthesis.cancel(); speakNow(text, rate, lang, id); },
  stop: () => speechSynthesis.cancel(),
  announce: text => announce(text),
  share: (title, text) => { ipcRenderer.send("copy", (title ? title + "\n" : "") + (text || "")); announce("Copied to the clipboard. Paste it where you want to share it."); },
  openLink: url => ipcRenderer.send("open", url),
  openUrl: url => ipcRenderer.send("open", url),
  keepAwake: on => ipcRenderer.send("awake", !!on),
  fetchLibrary: url => ipcRenderer.send("fetch", url),
});
