// Dice Dash Party for Android: screens, turns and minigames. Copyright (C) 2026 carol. GNU AGPL v3 or later.
"use strict";
let g = null, cur = null;
const SND = { good: [[988,.08],[1319,.2]], bad: [[300,.15],[220,.25]], event: [[523,.1],[784,.1],[659,.15]], step: [[500,.04]], dice: [[200,.04],[260,.04],[200,.05],[300,.06]], star: [[659,.1],[784,.1],[1047,.1],[1319,.35]], turn: [[660,.2]], mine: [[660,.15],[880,.3]], go: [[1047,.25]], right: [[784,.08],[1047,.15]], wrong: [[220,.25]], win: [[523,.12],[659,.12],[784,.12],[1047,.4]] };
const NOTES = { Up: 880, Right: 659, Left: 523, Down: 392 };
const HELP = "Race around the Sunny Boardwalk and buy stars for 20 coins each. Most stars wins, and coins break ties. Each turn, use an item if you like, then roll. When you pass the star with 20 coins you may buy it. Blue spaces give 3 coins, red spaces take 3. After everyone moves, all players play a minigame for coins. In the last 3 rounds, blue and red spaces count double.";
function hush() { if (native) native.stop(); }
function info() {
  const b = $("info"); b.textContent = ""; if (!g) return;
  b.append(el("h2", { textContent: `Round ${Math.min(g.round, g.rounds)} of ${g.rounds}${g.frenzy() ? ", Final Frenzy" : ""}. The star is on space ${g.star + 1}.` }), ...g.players.map(p => el("p", { textContent: `${p.name}: ${plural(p.stars, "star")}, ${plural(p.coins, "coin")}, on space ${p.pos + 1}, ${SPACE[BOARD[p.pos]]}, ${plural(g.toStar(p.pos), "space")} from the star. ${p.items.length ? "Items: " + joinAnd(p.items) + "." : "No items."}` })),
    el("details", {}, el("summary", { textContent: "The board" }), el("ol", {}, ...[...BOARD].map((c, i) => el("li", { textContent: SPACE[c] + (i === g.star ? ". The star is here" : "") + g.players.filter(p => p.pos === i).map(p => ". " + p.name + " is here").join("") })))), button("New game", () => { if (confirm("Leave this game?")) setup(); }));
}
function setup() {
  run(async () => {
    g = null; info(); const s = store.get("setup", { seats: [["Pip",0],["Rosie",2],["Clover",2],["Juno",4]], rounds: 0, bonus: true }), box = el("div"), rows = [];
    s.seats.forEach(([name, k], i) => { const n = el("input", { type: "text", value: name }), [l, sel] = pickList(`Player ${i+1} is`, ["Human","Computer, easy","Computer, normal","Computer, hard","Nobody"], k); rows.push([n, sel]); box.append(field(`Player ${i+1} name, ${CHARACTERS[i].join(" ")}`, n), l); });
    const [rl, rs] = pickList("Rounds", ["5 rounds","10 rounds","15 rounds","20 rounds"], s.rounds), bonus = el("input", { type: "checkbox", checked: s.bonus });
    box.append(rl, el("label", { className: "check" }, bonus, " Bonus stars at the end"), settingsPanel());
    for (;;) {
      const c = await ask("Choose the players", [["Start game", 1], ["How to play", 2]], box);
      if (c === 2) { await ask(HELP, [["Back", 0]]); continue; }
      const o = { seats: rows.map(([n, k], i) => [n.value.trim() || CHARACTERS[i][0], +k.value]), rounds: +rs.value, bonus: bonus.checked };
      if (!o.seats.some(x => x[1] === 0)) { $("latest").textContent = "At least one player must be Human."; continue; }
      store.set("setup", o); setTimeout(() => run(play)); return;
    }
  });
}
async function turn(p) {
  cur = p; const human = !p.level; info();
  await post(`${p.name}'s turn. ${plural(p.coins, "coin")}, ${plural(p.stars, "star")}. The star is ${plural(g.toStar(p.pos), "space")} ahead.`, human ? SND.mine : SND.turn);
  if (human) {
    for (;;) {
      const c = await ask(`${p.name}, your turn`, [["Roll the dice", "roll"], ...(g.dice === 1 ? p.items.map(i => [`Use ${i}: ${ITEMS[i][1]}`, i]) : [])]);
      if (c === "roll") break; await post(g.use(p, c), SND.event); info();
    }
  } else { const it = cpuItem(g, p); if (it) { await post(g.use(p, it), SND.event); info(); } }
  const d = g.roll(); let left = d.reduce((a, b) => a + b, 0);
  await post(d.length > 1 ? `${p.name} rolls ${joinAnd(d.map(String))}, total ${left}.` : `${p.name} rolls a ${left}.`, SND.dice);
  while (left-- > 0) {
    const star = g.step(p); tone(SND.step); await wait(160); if (!star) continue;
    if (p.coins < STAR_PRICE) { await post(`${p.name} reaches the star, but has only ${plural(p.coins, "coin")}. A star costs ${STAR_PRICE}.`, SND.bad); continue; }
    if (human && !await ask(`You reached the star! Buy it for ${STAR_PRICE} coins? You have ${p.coins}.`, [["Yes, buy the star", true], ["No thanks", false]])) continue;
    g.buyStar(p); info(); await post(`${p.name} buys a star! ${p.name} now has ${plural(p.stars, "star")}. The star flies to space ${g.star + 1}.`, SND.star);
  }
  const [msg, snd, shop] = g.land(p); info(); await post(msg, SND[snd]); if (!shop) return;
  if (!human) { const it = cpuShop(g, p); if (it) g.buy(p, it); info(); return post(`${p.name} buys ${it ? "a " + it : "nothing"}.`); }
  if (p.items.length >= MAX_ITEMS) return post("Your bag is full, so you can't buy anything.");
  const it = await ask(`Welcome to the shop! You have ${plural(p.coins, "coin")}.`, [...Object.keys(ITEMS).filter(i => p.coins >= ITEMS[i][0]).map(i => [`${i}, ${ITEMS[i][0]} coins: ${ITEMS[i][1]}`, i]), ["Leave the shop", null]]);
  if (it) { g.buy(p, it); info(); await post(`You buy a ${it}. Thank you!`, SND.good); }
}
// A pad of big buttons for minigames. Returns a function to remove it.
function pad(labels, fn) { const box = $("actions"); box.textContent = ""; for (const l of labels) { let t = 0; const hit = () => { const n = performance.now(); if (n - t < 40) return; t = n; fn(l); }; const b = el("button", { type: "button", textContent: l, style: "min-height:90px;touch-action:manipulation" }); let down = false; b.addEventListener("pointerdown", () => { down = true; hit(); }); b.addEventListener("click", () => { if (!down) hit(); down = false; }); box.append(b); } box.firstChild.focus(); return () => { box.textContent = ""; }; }
const tap = (labels, ms) => new Promise((ok, no) => { const G = gen; let t; const off = pad(labels, l => { clearTimeout(t); off(); G === gen ? ok(l) : no(CANCEL); }); if (ms) t = setTimeout(() => { off(); G === gen ? ok(null) : no(CANCEL); }, ms); });
const MG = [
  { k: "quick", t: "Quick Draw", low: true, f: s => s + " milliseconds", r: "Wait for the GO sound, then press the big button as fast as you can. 3 tries. Pressing too soon counts as 1 second.", async play() {
    let sum = 0;
    for (let n = 1; n <= 3; n++) {
      await post(`Try ${n} of 3. Wait for it.`); hush(); let t0 = 0, done, G = gen; const res = new Promise(ok => { done = ok; });
      const off = pad(["Press on GO"], () => done(t0 ? Math.round(performance.now() - t0) : -1));
      setTimeout(() => { if (G !== gen) return; t0 = performance.now(); tone(SND.go); $("actions").firstChild && ($("actions").firstChild.style.background = "#087a08"); }, 1500 + rnd(2500)); const late = setTimeout(() => done(-2), 6500);
      let ms = await res; clearTimeout(late); if (G !== gen) throw CANCEL; G = -1; off();
      if (ms < 0) tone(SND.wrong); await post(ms === -1 ? "Too soon! 1 second penalty." : ms === -2 ? "Too slow! 1500 milliseconds." : ms + " milliseconds."); sum += ms === -1 ? 1000 : ms === -2 ? 1500 : Math.min(ms, 1500);
    }
    return Math.round(sum / 3); } },
  { k: "mash", t: "Mash Mania", f: s => plural(s, "press"), r: "After three ticks and the GO sound, press the big button as many times as you can in 5 seconds.", async play() {
    let n = 0, go = false; const off = pad(["Press!"], () => { if (go) { n++; if (n % 2) tone(SND.step); } });
    for (let i = 0; i < 3; i++) { tone(SND.step); await wait(650); } tone(SND.go); go = true; await wait(5000); go = false; off(); await post(`Time! ${plural(n, "press")}.`, SND.bad); return n; } },
  { k: "echo", t: "Echo Notes", f: s => plural(s, "note"), r: "Listen to a tune, then play it back. Up is the highest note, then Right, then Left, and Down is the lowest. The tune grows each time.", async play() {
    const K = Object.keys(NOTES), seq = [choose(K), choose(K)]; let best = 0;
    for (const k of K) { await post(k); tone([[NOTES[k], .35]]); await wait(600); }
    for (;;) {
      await post(`Listen: ${plural(seq.length, "note")}.`); hush(); for (const k of seq) { tone([[NOTES[k], .35]]); await wait(600); }
      $("latest").textContent = "Your turn.";
      const why = await new Promise((ok, no) => { const G = gen; let i = 0, t; const end = v => { clearTimeout(t); off(); G === gen ? ok(v) : no(CANCEL); }, arm = () => { clearTimeout(t); t = setTimeout(() => end("Time is up."), 10000); }; const off = pad(K, k => { tone([[NOTES[k], .3]]); if (k !== seq[i]) return end(`Oops, that should have been ${seq[i]}.`); if (++i === seq.length) return end(""); arm(); }); arm(); });
      if (why) { await wait(350); await post(`${why} You repeated ${plural(best, "note")}.`, SND.wrong); return best; }
      best = seq.length; if (best >= 20) return best; seq.push(choose(K)); await wait(400); tone(SND.right); await wait(600);
    } } },
  { k: "beeps", t: "Beep Counter", f: s => s + " right", r: "Count the quick beeps, then press how many you heard. 4 rounds.", async play() {
    let ok = 0; for (let r = 1; r <= 4; r++) { const n = 3 + rnd(7); await post(`Round ${r} of 4. Count the beeps.`); hush(); for (let i = 0; i < n; i++) { tone([[900, .08]]); await wait(200 + rnd(220)); }
      $("latest").textContent = "How many beeps?"; const a = +await tap(["3","4","5","6","7","8","9"]); if (a === n) ok++; await post(a === n ? `Yes, ${n}!` : `No, it was ${n}.`, a === n ? SND.right : SND.wrong); } return ok; } },
  { k: "pitch", t: "High or Low", f: s => s + " right", r: "You hear two notes. Is the second one higher or lower? 8 rounds.", async play() {
    let ok = 0; const G = [7,5,4,3,3,2,2,1]; for (let r = 0; r < 8; r++) { const a = G[r] + rnd(25 - 2 * G[r]), up = rnd(2) === 1, hz = x => 262 * 2 ** (x / 12); await post(`Round ${r + 1} of 8.`); hush(); tone([[hz(a), .4]]); await wait(750); tone([[hz(up ? a + G[r] : a - G[r]), .4]]); await wait(500);
      $("latest").textContent = "Higher or lower?"; const right = (await tap(["Higher","Lower"]) === "Higher") === up; if (right) ok++; await post((right ? "Correct, " : "No, it was ") + (up ? "higher." : "lower."), right ? SND.right : SND.wrong); } return ok; } }
];
async function minigame() {
  const m = choose(MG.filter(x => x.k !== g.last)); g.last = m.k; const scores = [], many = g.players.filter(p => !p.level).length > 1;
  await post(`Minigame time! ${m.t}. ${m.r}`, SND.event);
  for (const p of g.players) {
    if (p.level) { scores.push(cpuScore(m.k, p.level)); continue; }
    // The minigames need sound, so make sure it is on while they are played.
    await ask((many ? `Pass the phone to ${p.name}. ` : "") + `${p.name}, ready for ${m.t}?`, [["I'm ready", 1]]); const was = prefs.sound; prefs.sound = true; try { scores.push(await m.play()); } finally { prefs.sound = was; }
  }
  const res = g.award(scores, m.low).map(([p, r, c, s]) => `Place ${r}: ${p.name}, ${m.f(s)}${c ? ", plus " + plural(c, "coin") : ""}`); info(); tone(SND.win);
  await ask(`${m.t} results. ${res.join(". ")}.`, [["Continue", 1]]);
}
async function play() {
  const s = store.get("setup", null), players = []; s.seats.forEach(([n, k], i) => { if (k < 4) players.push(new Player(n, i, k)); }); g = new Game(players, [5,10,15,20][s.rounds], s.bonus);
  for (; g.round <= g.rounds; g.round++) {
    await post(`Round ${g.round} of ${g.rounds}.` + (g.frenzy() && g.round === g.rounds - 2 ? " Final Frenzy! Blue and red spaces now count double." : g.round === g.rounds ? " This is the last round!" : ""), SND.event);
    for (const p of g.players) await turn(p);
    await minigame();
  }
  const parts = ["The party is over!", ...(g.bonus ? g.bonusStars() : [])], st = g.standings(), w = st.filter(x => x[0] === 1).map(x => x[1].name); tone(SND.win);
  const c = await ask(`${parts.join(" ")} ${w.length === 1 ? "The winner is " + w[0] : "It's a tie between " + joinAnd(w)}! Final standings. ${st.map(([r, p]) => `Place ${r}: ${p.name}, ${plural(p.stars, "star")}, ${plural(p.coins, "coin")}`).join(". ")}.`, [["Play again", 1], ["Change players", 2]]);
  setTimeout(() => c === 1 ? run(play) : setup());
}
window.appBack = () => { if (!g) return false; if (confirm("Leave this game?")) setup(); return true; };
setup();
