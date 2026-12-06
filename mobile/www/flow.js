// Turn-taking helpers: a spoken history, pauses, and choices. Copyright (C) 2026 carol. GNU AGPL v3 or later.
"use strict";
let gen = 0;
const CANCEL = { cancelled: true };
function wait(ms) { const g = gen; return new Promise((ok, no) => setTimeout(() => g === gen ? ok() : no(CANCEL), ms)); }
// Add a line to the history and give it time to be heard before going on.
function post(text, notes) {
  if (notes) tone(notes);
  $("log").append(el("p", { textContent: text })); while ($("log").children.length > 60) $("log").firstChild.remove();
  $("latest").textContent = text;
  const sr = screenReader();
  if (prefs.speech && native && !sr) native.speak(text, prefs.rate, false);
  return wait(sr || (prefs.speech && native) ? 500 + text.length * 62 : 900);
}
// Show buttons and wait for one to be pressed.
function ask(prompt, choices, extra, quiet) {
  const box = $("actions"), g = gen; box.textContent = "";
  return new Promise(ok => {
    const h = el("h2", { textContent: prompt, tabIndex: -1 }); box.append(h); if (extra) box.append(extra);
    for (const [label, value] of choices) box.append(button(label, () => { if (g !== gen) return; box.textContent = ""; if (native) native.stop(); ok(value); }));
    h.focus(); if (!quiet && prefs.speech && native && !screenReader()) native.speak(prompt, prefs.rate, false);
  });
}
function run(fn) { gen++; $("actions").textContent = ""; $("log").textContent = ""; $("latest").textContent = ""; if (native) native.stop(); fn().catch(e => { if (e !== CANCEL) { console.error(e); $("status").textContent = "Something went wrong. Please start a new game."; } }); }
const joinAnd = (a, none) => !a.length ? none || "nothing" : a.length === 1 ? a[0] : a.slice(0, -1).join(", ") + " and " + a[a.length - 1];
function pickList(label, items, value) { const s = el("select", {}, ...items.map((t, i) => el("option", { value: i, textContent: t }))); s.value = value || 0; return [field(label, s), s]; }
