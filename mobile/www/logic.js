// Dice Dash Party rules. Copyright (C) 2026 carol. GNU AGPL v3 or later.
"use strict";
const CHARACTERS = [["Pip","the penguin"],["Rosie","the fox"],["Clover","the bunny"],["Juno","the owl"]];
const BOARD = "SBBEBRBIBBERHBBEBRBIBEBRBHBERBIB", N = 32, STAR_PRICE = 20, MAX_ITEMS = 3;
const SPACE = { S: "Start", B: "Blue, gain 3 coins", R: "Red, lose 3 coins", E: "Event", I: "Item", H: "Shop" };
const ITEMS = { "Double Dice": [5,"roll two dice this turn"], "Triple Dice": [10,"roll three dice this turn"], "Star Warp": [12,"jump to the space just before the star"], "Coin Magnet": [8,"pull 5 coins from the richest other player"], "Swap Bell": [10,"swap places with a random other player"] };
const rnd = n => Math.floor(Math.random() * n), choose = a => a[rnd(a.length)], mod = (a, n) => ((a % n) + n) % n;
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : w.endsWith("s") ? "es" : "s"}`;
const top1 = (a, f) => { const m = Math.max(...a.map(f)); return choose(a.filter(x => f(x) === m)); };
class Player {
  constructor(name, char, level) { Object.assign(this, { name, char, level, coins: 10, stars: 0, items: [], pos: 0, wins: 0, peak: 10, events: 0 }); }
  add(n) { const b = this.coins; this.coins = Math.max(0, b + n); this.peak = Math.max(this.peak, this.coins); return this.coins - b; }
}
class Game {
  constructor(players, rounds, bonus) { Object.assign(this, { players, rounds, bonus, round: 1, star: null, dice: 1, last: null }); this.moveStar(true); }
  frenzy() { return this.rounds >= 5 && this.round > this.rounds - 3; }
  moveStar(first) { let c = [...BOARD].map((x, i) => i).filter(i => BOARD[i] === "B" && i !== this.star); if (first) c = c.filter(i => i >= 8 && i <= 24); else { const near = c.filter(i => this.players.every(p => mod(i - p.pos, N) >= 6)); if (near.length) c = near; } this.star = choose(c); }
  toStar(pos) { return mod(this.star - pos, N) || N; }
  roll() { const d = Array.from({ length: this.dice }, () => rnd(10) + 1); this.dice = 1; return d; }
  step(p) { p.pos = (p.pos + 1) % N; return p.pos === this.star; }
  buyStar(p) { p.coins -= STAR_PRICE; p.stars++; this.moveStar(); }
  land(p) {
    const k = BOARD[p.pos], m = this.frenzy() ? 2 : 1;
    if (k === "B") return [`${p.name} lands on a blue space and gets ${plural(p.add(3*m), "coin")}.`, "good"];
    if (k === "R") { const l = -p.add(-3*m); return [l ? `${p.name} lands on a red space and loses ${plural(l, "coin")}.` : `${p.name} lands on a red space, but has no coins to lose.`, "bad"]; }
    if (k === "E") return [this.event(p), "event"];
    if (k === "I") { if (p.items.length >= MAX_ITEMS) { p.add(3); return [`${p.name} lands on an item space, but their bag is full, so they get 3 coins instead.`, "good"]; } const it = choose(Object.keys(ITEMS)); p.items.push(it); return [`${p.name} lands on an item space and gets a ${it}!`, "good"]; }
    if (k === "H") return [`${p.name} lands on the shop space.`, "event", true];
    return [`${p.name} lands on the Start space.`, "step"];
  }
  event(p) {
    p.events++; const others = this.players.filter(o => o !== p), k = choose(["gull","ice","warp","swap","charity","treasure","gift","wind"]);
    if (k === "gull") return `Event! A cheeky seagull snatches ${plural(-p.add(-5), "coin")} from ${p.name}.`;
    if (k === "ice") { this.players.forEach(o => o.add(3)); return "Event! The ice cream truck rolls by and everyone gets 3 coins."; }
    if (k === "warp") { p.pos = mod(this.star - 1, N); return `Event! A friendly dolphin carries ${p.name} to the space just before the star.`; }
    if (k === "swap" && others.length) { const o = choose(others); [p.pos, o.pos] = [o.pos, p.pos]; return `Event! A whirlwind swaps the places of ${p.name} and ${o.name}.`; }
    if (k === "charity" && others.length) { const r = top1(this.players, x => x.coins), q = top1(this.players, x => -x.coins); if (r.coins === q.coins) return "Event! Beach charity day, but everyone is equally rich."; const a = -r.add(-5); q.add(a); return `Event! Beach charity day: ${r.name}, the richest player, gives ${plural(a, "coin")} to ${q.name}.`; }
    if (k === "treasure") { p.add(8); return `Event! ${p.name} digs up a treasure chest with 8 coins!`; }
    if (k === "gift") { if (p.items.length < MAX_ITEMS) { const it = choose(Object.keys(ITEMS)); p.items.push(it); return `Event! A street magician gives ${p.name} a ${it}.`; } p.add(5); return `Event! A street magician gives ${p.name} 5 coins.`; }
    p.pos = mod(p.pos - 3, N); return `Event! A gust of sea wind blows ${p.name} back 3 spaces.`;
  }
  buy(p, it) { if (p.coins < ITEMS[it][0] || p.items.length >= MAX_ITEMS) return false; p.coins -= ITEMS[it][0]; p.items.push(it); return true; }
  use(p, it) {
    p.items.splice(p.items.indexOf(it), 1); const others = this.players.filter(o => o !== p);
    if (it === "Double Dice") { this.dice = 2; return `${p.name} uses a Double Dice and will roll two dice.`; }
    if (it === "Triple Dice") { this.dice = 3; return `${p.name} uses a Triple Dice and will roll three dice.`; }
    if (it === "Star Warp") { p.pos = mod(this.star - 1, N); return `${p.name} uses a Star Warp and zips to the space just before the star!`; }
    if (!others.length) return `${p.name} uses a ${it}, but nobody is around.`;
    if (it === "Coin Magnet") { const r = top1(others, x => x.coins), a = -r.add(-5); p.add(a); return `${p.name} uses a Coin Magnet and pulls ${plural(a, "coin")} from ${r.name}.`; }
    const o = choose(others); [p.pos, o.pos] = [o.pos, p.pos]; return `${p.name} rings a Swap Bell and trades places with ${o.name}!`;
  }
  award(scores, low) { return this.players.map((p, i) => { const r = 1 + scores.filter(t => low ? t < scores[i] : t > scores[i]).length, c = p.add({ 1: 10, 2: 5, 3: 2 }[r] || 0); if (r === 1) p.wins++; return [p, r, c, scores[i]]; }).sort((a, b) => a[1] - b[1]); }
  bonusStars() { const out = []; for (const [t, k, w] of [["Minigame Star","wins","won the most minigames"],["Rich Star","peak","held the most coins at one time"],["Surprise Star","events","landed on the most event spaces"]]) { const m = Math.max(...this.players.map(p => p[k])); if (m <= 0) continue; const ws = this.players.filter(p => p[k] === m); ws.forEach(p => p.stars++); out.push(`The ${t} goes to ${ws.map(p => p.name).join(" and ")}, who ${w}.`); } return out; }
  standings() { const s = p => p.stars * 10000 + p.coins; return this.players.map(p => [1 + this.players.filter(q => s(q) > s(p)).length, p]).sort((a, b) => a[0] - b[0]); }
}
function cpuItem(g, p) {
  const d = g.toStar(p.pos), has = x => p.items.includes(x), rich = p.coins >= STAR_PRICE, others = g.players.filter(o => o !== p);
  if (has("Star Warp") && rich && d > 8) return "Star Warp";
  if (has("Triple Dice") && rich && d >= 4 && d <= 30) return "Triple Dice";
  if (has("Double Dice") && rich && d >= 3 && d <= 20) return "Double Dice";
  if (has("Coin Magnet") && others.some(o => o.coins >= 5)) return "Coin Magnet";
  if (has("Swap Bell") && p.level >= 2 && others.some(o => g.toStar(o.pos) < Math.min(d, 6))) return "Swap Bell";
  return p.items.length >= MAX_ITEMS && p.level === 1 ? p.items[0] : null;
}
function cpuShop(g, p) { if (p.items.length >= MAX_ITEMS) return null; const spare = p.coins - (p.level >= 2 ? STAR_PRICE : 8); return ["Star Warp","Triple Dice","Coin Magnet","Double Dice"].find(i => ITEMS[i][0] <= spare) || null; }
const gauss = (m, s) => m + s * Math.sqrt(-2 * Math.log(1 - Math.random())) * Math.cos(2 * Math.PI * Math.random());
function cpuScore(k, l) {
  const hits = (n, p) => Array.from({ length: n }, () => Math.random() < p).filter(Boolean).length;
  if (k === "quick") return Math.max(150, Math.round(gauss([0,480,380,300][l], 45)));
  if (k === "mash") return Math.max(5, Math.round(gauss([0,24,32,40][l], 4)));
  if (k === "echo") { const [a, b] = [0,[2,5],[4,8],[7,11]][l]; return a + rnd(b - a + 1); }
  return k === "beeps" ? hits(4, [0,.45,.7,.9][l]) : hits(8, [0,.6,.78,.92][l]);
}
if (typeof module !== "undefined") module.exports = { Game, Player, cpuItem, cpuShop, cpuScore, STAR_PRICE, BOARD, N };
