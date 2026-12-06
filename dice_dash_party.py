#!/usr/bin/env python3
"""Dice Dash Party - an accessible party board game for GTK3.

Race around the Sunny Boardwalk, collect coins, buy stars and battle in
quick minigames after every round. The player with the most stars when the
last round ends wins.

Made for blind and sighted players:
  * every action has a key command and a button
  * events are spoken with a built-in voice (espeak-ng) and shown as text,
    so screen readers such as Orca can read them too
  * all minigames are played by sound and keyboard, with big visuals too
  * sound effects for dice, footsteps, coins, stars, events and more
  * explore the board space by space with the arrow keys
  * large text and high contrast options
  * 1 to 4 players: people take turns at one computer (hot seat), and
    computer players fill the other seats

Copyright (C) 2026 carol. Licensed under the GNU AGPL version 3 or later.
"""

import json
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import wave

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

import app_voices  # noqa: E402

try:
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst  # noqa: E402
    Gst.init(None)
except (ValueError, ImportError):
    Gst = None

APP_NAME = "Dice Dash Party"
VERSION = "1.0.0"

# --------------------------------------------------------------------------
# Characters, board and items
# --------------------------------------------------------------------------
CHARACTERS = [
    ("Pip", "the penguin", (0.25, 0.55, 0.98)),
    ("Rosie", "the fox", (0.98, 0.55, 0.15)),
    ("Clover", "the bunny", (0.30, 0.80, 0.35)),
    ("Juno", "the owl", (0.66, 0.40, 0.90)),
    ("Shelly", "the turtle", (0.15, 0.75, 0.75)),
    ("Ziggy", "the cat", (0.92, 0.30, 0.35)),
]

# S start, B blue (+3 coins), R red (-3 coins), E event, I free item, H shop
BOARD = "SBBEBRBIBBERHBBEBRBIBEBRBHBERBIB"
N = len(BOARD)
SPACE_NAMES = {
    "S": "Start space",
    "B": "blue space, gain 3 coins",
    "R": "red space, lose 3 coins",
    "E": "event space, something surprising happens",
    "I": "item space, get a free item",
    "H": "shop space, buy items",
}
SPACE_SHORT = {"S": "Start", "B": "Blue", "R": "Red", "E": "Event", "I": "Item", "H": "Shop"}
SPACE_COLORS = {
    "S": (0.95, 0.85, 0.35), "B": (0.23, 0.48, 0.85), "R": (0.84, 0.27, 0.25),
    "E": (0.18, 0.67, 0.36), "I": (0.61, 0.35, 0.71), "H": (0.90, 0.49, 0.13),
}
SPACE_MARKS = {"S": "GO", "B": "+", "R": "-", "E": "?", "I": "!", "H": "$"}

STAR_PRICE = 20
MAX_ITEMS = 3
START_COINS = 10
# name: (shop price, description)
ITEMS = {
    "Double Dice": (5, "roll two dice this turn"),
    "Triple Dice": (10, "roll three dice this turn"),
    "Star Warp": (12, "jump to the space just before the star"),
    "Coin Magnet": (8, "pull 5 coins from the richest other player"),
    "Swap Bell": (10, "swap places with a random other player"),
}
ITEM_NAMES = list(ITEMS)
EVENTS = ["gull", "icecream", "warp", "swap", "charity", "treasure", "gift", "wind"]

LEVELS = ["Human", "Computer, easy", "Computer, normal", "Computer, hard"]
SEAT_CHOICES = LEVELS + ["Nobody"]
ROUND_CHOICES = [5, 10, 15, 20]
SPEEDS = {"Slow": 1500, "Normal": 800, "Fast": 300}
STEP_MS = {"Slow": 380, "Normal": 260, "Fast": 140}
PRIZES = {1: 10, 2: 5, 3: 2}


def ordinal(n):
    return {1: "1st", 2: "2nd", 3: "3rd"}.get(n, f"{n}th")


def plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def join_and(items):
    items = list(items)
    if not items:
        return "nobody"
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]


# --------------------------------------------------------------------------
# Game rules (no GTK in here, so the tests can play thousands of games)
# --------------------------------------------------------------------------
class Player:
    def __init__(self, name, char, level):
        self.name = name
        self.char = char
        self.level = level            # 0 human, 1..3 computer
        self.coins = START_COINS
        self.stars = 0
        self.items = []
        self.pos = 0
        self.mg_wins = 0
        self.peak = START_COINS
        self.events = 0

    @property
    def human(self):
        return self.level == 0

    @property
    def color(self):
        return CHARACTERS[self.char][2]

    @property
    def full_name(self):
        n, what, _ = CHARACTERS[self.char]
        return self.name if self.name != n else f"{n} {what}"

    def add(self, n):
        before = self.coins
        self.coins = max(0, self.coins + n)
        self.peak = max(self.peak, self.coins)
        return self.coins - before


class Game:
    def __init__(self, players, rounds=10, bonus=True, rng=None):
        self.rng = rng or random.Random()
        self.players = players
        self.rounds = rounds
        self.bonus = bonus
        self.round = 1
        self.turn = 0
        self.star = None
        self.dice_count = 1
        self.last_mg = None
        self.move_star(first=True)

    @property
    def current(self):
        return self.players[self.turn]

    def frenzy(self):
        return self.rounds >= 5 and self.round > self.rounds - 3

    def move_star(self, first=False):
        cands = [i for i, c in enumerate(BOARD) if c == "B" and i != self.star]
        if first:
            cands = [i for i in cands if 8 <= i <= 24]
        else:
            near = [i for i in cands if all((i - p.pos) % N >= 6 for p in self.players)]
            cands = near or cands
        self.star = self.rng.choice(cands)

    def dist_to_star(self, pos):
        return (self.star - pos) % N or N

    def roll(self):
        dice = [self.rng.randint(1, 10) for _ in range(self.dice_count)]
        self.dice_count = 1
        return dice

    def step(self, p):
        """Move one space. Returns True when the player is now on the star space."""
        p.pos = (p.pos + 1) % N
        return p.pos == self.star

    def buy_star(self, p):
        p.coins -= STAR_PRICE
        p.stars += 1
        old = self.star
        self.move_star()
        return old

    def land(self, p):
        """Apply the space the player stopped on. Returns (message, sound, extra)."""
        kind = BOARD[p.pos]
        mult = 2 if self.frenzy() else 1
        if kind == "B":
            got = p.add(3 * mult)
            return f"{p.name} lands on a blue space and gets {plural(got, 'coin')}.", "coin", None
        if kind == "R":
            lost = -p.add(-3 * mult)
            if lost == 0:
                return f"{p.name} lands on a red space, but has no coins to lose.", "lose", None
            return f"{p.name} lands on a red space and loses {plural(lost, 'coin')}.", "lose", None
        if kind == "E":
            msg, snd = self.event(p)
            return msg, snd, None
        if kind == "I":
            if len(p.items) >= MAX_ITEMS:
                got = p.add(3)
                return (f"{p.name} lands on an item space, but their bag is full, "
                        f"so they get {plural(got, 'coin')} instead."), "coin", None
            item = self.rng.choice(ITEM_NAMES)
            p.items.append(item)
            return f"{p.name} lands on an item space and gets a {item}!", "item", None
        if kind == "H":
            return f"{p.name} lands on the shop space.", "shop", "shop"
        return f"{p.name} lands on the Start space.", "step", None

    def event(self, p):
        p.events += 1
        others = [o for o in self.players if o is not p]
        k = self.rng.choice(EVENTS)
        if k == "gull":
            lost = -p.add(-5)
            return (f"Event! A cheeky seagull swoops down and snatches "
                    f"{plural(lost, 'coin')} from {p.name}."), "gull"
        if k == "icecream":
            for o in self.players:
                o.add(3)
            return "Event! The ice cream truck rolls by and everyone gets 3 coins.", "icecream"
        if k == "warp":
            p.pos = (self.star - 1) % N
            return (f"Event! A friendly dolphin carries {p.name} to the space "
                    f"just before the star."), "splash"
        if k == "swap" and others:
            o = self.rng.choice(others)
            p.pos, o.pos = o.pos, p.pos
            return f"Event! A whirlwind swaps the places of {p.name} and {o.name}.", "whirl"
        if k == "charity" and others:
            rich = max(self.players, key=lambda x: (x.coins, self.rng.random()))
            poor = min(self.players, key=lambda x: (x.coins, self.rng.random()))
            if rich is not poor and rich.coins > 0:
                amount = -rich.add(-5)
                poor.add(amount)
                return (f"Event! Beach charity day: {rich.name}, the richest player, "
                        f"gives {plural(amount, 'coin')} to {poor.name}."), "charity"
            return "Event! Beach charity day, but everyone is equally rich.", "charity"
        if k == "treasure":
            got = p.add(8)
            return f"Event! {p.name} digs up a buried treasure chest with {got} coins!", "treasure"
        if k == "gift":
            if len(p.items) < MAX_ITEMS:
                item = self.rng.choice(ITEM_NAMES)
                p.items.append(item)
                return f"Event! A street magician gives {p.name} a {item}.", "gift"
            got = p.add(5)
            return f"Event! A street magician gives {p.name} {got} coins.", "gift"
        # wind (also the fallback for swap or charity with one player)
        p.pos = (p.pos - 3) % N
        return f"Event! A gust of sea wind blows {p.name} back 3 spaces.", "wind"

    def buy_item(self, p, item):
        price = ITEMS[item][0]
        if p.coins < price or len(p.items) >= MAX_ITEMS:
            return False
        p.coins -= price
        p.items.append(item)
        return True

    def use_item(self, p, item):
        """Use an item before rolling. Returns (message, sound)."""
        p.items.remove(item)
        others = [o for o in self.players if o is not p]
        if item == "Double Dice":
            self.dice_count = 2
            return f"{p.name} uses a Double Dice and will roll two dice.", "powerup"
        if item == "Triple Dice":
            self.dice_count = 3
            return f"{p.name} uses a Triple Dice and will roll three dice.", "powerup"
        if item == "Star Warp":
            p.pos = (self.star - 1) % N
            return f"{p.name} uses a Star Warp and zips to the space just before the star!", "warp"
        if item == "Coin Magnet":
            if not others:
                return f"{p.name} uses a Coin Magnet, but nobody is around.", "item"
            rich = max(others, key=lambda x: (x.coins, self.rng.random()))
            got = -rich.add(-5)
            p.add(got)
            return (f"{p.name} uses a Coin Magnet and pulls {plural(got, 'coin')} "
                    f"from {rich.name}."), "magnet"
        if item == "Swap Bell":
            if not others:
                return f"{p.name} rings a Swap Bell, but nobody is around.", "bell"
            o = self.rng.choice(others)
            p.pos, o.pos = o.pos, p.pos
            return f"{p.name} rings a Swap Bell and trades places with {o.name}!", "bell"
        return f"{p.name} uses a {item}.", "item"

    def next_turn(self):
        """Advance to the next player. Returns True when the round's turns are over."""
        self.turn += 1
        if self.turn >= len(self.players):
            self.turn = 0
            return True
        return False

    def pick_minigame(self, keys):
        choices = [k for k in keys if k != self.last_mg] or list(keys)
        self.last_mg = self.rng.choice(choices)
        return self.last_mg

    @staticmethod
    def ranks(scores, low_better=False):
        """scores: list of numbers. Returns ranks (1 is best, ties share a rank)."""
        out = []
        for s in scores:
            better = sum(1 for t in scores if (t < s if low_better else t > s))
            out.append(better + 1)
        return out

    def award(self, scores, low_better=False):
        """Hand out minigame prizes. Returns a list of (player, rank, coins)."""
        ranks = self.ranks(scores, low_better)
        out = []
        for p, r in zip(self.players, ranks):
            got = p.add(PRIZES.get(r, 0))
            if r == 1:
                p.mg_wins += 1
            out.append((p, r, got))
        out.sort(key=lambda t: t[1])
        return out

    def end_round(self):
        """Returns True when the game is over."""
        self.round += 1
        return self.round > self.rounds

    def bonus_stars(self):
        """Give the bonus stars. Returns a list of messages."""
        msgs = []
        for title, attr, what in (("Minigame Star", "mg_wins", "won the most minigames"),
                                  ("Rich Star", "peak", "held the most coins at one time"),
                                  ("Surprise Star", "events", "landed on the most event spaces")):
            best = max(getattr(p, attr) for p in self.players)
            if best <= 0:
                continue
            winners = [p for p in self.players if getattr(p, attr) == best]
            for p in winners:
                p.stars += 1
            msgs.append(f"The {title} goes to {join_and(p.name for p in winners)}, "
                        f"who {what}.")
        return msgs

    def standings(self):
        order = sorted(self.players, key=lambda p: (-p.stars, -p.coins))
        out, prev, rank = [], None, 0
        for i, p in enumerate(order):
            key = (p.stars, p.coins)
            if key != prev:
                rank = i + 1
                prev = key
            out.append((rank, p))
        return out


# --------------------------------------------------------------------------
# Computer players
# --------------------------------------------------------------------------
def cpu_item_choice(game, p):
    """Which item (if any) a computer player uses before rolling."""
    d = game.dist_to_star(p.pos)
    have = set(p.items)
    can_buy = p.coins >= STAR_PRICE
    if "Star Warp" in have and can_buy and d > 8:
        return "Star Warp"
    if "Triple Dice" in have and can_buy and 4 <= d <= 30:
        return "Triple Dice"
    if "Double Dice" in have and can_buy and 3 <= d <= 20:
        return "Double Dice"
    if "Coin Magnet" in have and any(o.coins >= 5 for o in game.players if o is not p):
        return "Coin Magnet"
    if "Swap Bell" in have and p.level >= 2:
        if any(game.dist_to_star(o.pos) < min(d, 6) for o in game.players if o is not p):
            return "Swap Bell"
    if len(p.items) >= MAX_ITEMS and p.level == 1:
        return p.items[0]
    return None


def cpu_shop_choice(game, p):
    if len(p.items) >= MAX_ITEMS:
        return None
    spare = p.coins - (STAR_PRICE if p.level >= 2 else 8)
    wish = ["Star Warp", "Triple Dice", "Coin Magnet", "Double Dice"]
    if p.level == 1:
        game.rng.shuffle(wish)
    for item in wish:
        if ITEMS[item][0] <= spare:
            return item
    return None


def cpu_score(kind, level, rng):
    if kind == "quick":
        return max(150, int(rng.gauss({1: 480, 2: 380, 3: 300}[level], 45)))
    if kind == "mash":
        return max(5, int(rng.gauss({1: 24, 2: 32, 3: 40}[level], 4)))
    if kind == "echo":
        return rng.randint(*{1: (2, 5), 2: (4, 8), 3: (7, 11)}[level])
    if kind == "beeps":
        p = {1: 0.45, 2: 0.7, 3: 0.9}[level]
        return sum(rng.random() < p for _ in range(BeepCounter.ROUNDS))
    if kind == "pitch":
        p = {1: 0.6, 2: 0.78, 3: 0.92}[level]
        return sum(rng.random() < p for _ in range(HighLow.ROUNDS))
    return 0


# --------------------------------------------------------------------------
# Speech and sound
# --------------------------------------------------------------------------
class Speaker:
    """The voice chosen in app_voices. Messages queue up; urgent ones interrupt."""

    def __init__(self):
        self.exe = shutil.which("espeak-ng") or shutil.which("espeak")
        self.proc = None
        self.rate = 175
        self.enabled = True
        self.queue = []
        self.last = ""

    def busy(self):
        return (self.proc is not None and self.proc.poll() is None) or bool(self.queue)

    def say(self, text, urgent=False):
        if not text:
            return
        self.last = text
        if not self.exe or not self.enabled:
            return
        if urgent:
            self.stop()
        self.queue.append(text)
        self.pump()

    def pump(self):
        if self.queue and not (self.proc is not None and self.proc.poll() is None):
            text = self.queue.pop(0)
            try:
                self.proc = app_voices.start(text, self.rate)
            except OSError:
                self.proc = None
        return True

    def stop(self):
        self.queue.clear()
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
        self.proc = None


NOTE_FREQ = {"Up": 880.0, "Right": 659.25, "Left": 523.25, "Down": 392.0}


class Sounds:
    """Sound effects, synthesised once into small WAV files and played with GStreamer."""
    RATE = 22050

    def __init__(self):
        self.enabled = True
        self.playing = []
        self.dir = os.path.join(GLib.get_user_cache_dir(), "dice-dash-party", "sounds-2")
        self.ok = Gst is not None and Gst.ElementFactory.find("playbin") is not None
        if self.ok:
            try:
                self.make_all()
            except OSError:
                self.ok = False

    def tone(self, freq, dur, vol=0.4, kind="sine", decay=6.0, f_end=None, attack=0.008):
        n = int(self.RATE * dur)
        out, ph = [], 0.0
        for i in range(n):
            t = i / self.RATE
            f = freq if f_end is None else freq + (f_end - freq) * i / n
            ph += 2 * math.pi * f / self.RATE
            if kind == "square":
                s = 0.5 if math.sin(ph) >= 0 else -0.5
            elif kind == "tri":
                s = 2 / math.pi * math.asin(math.sin(ph))
            else:
                s = math.sin(ph) + 0.25 * math.sin(2 * ph)
            env = min(1.0, t / attack) * math.exp(-t * decay) * min(1.0, (dur - t) * 40)
            out.append(s * env * vol)
        return out

    def noise(self, dur, vol=0.4, decay=20.0, smooth=1, swell=False):
        rng = random.Random(7)
        n = int(self.RATE * dur)
        raw = [rng.uniform(-1, 1) for _ in range(n)]
        if smooth > 1:
            acc, buf = 0.0, []
            for i, v in enumerate(raw):
                acc += v
                if i >= smooth:
                    acc -= raw[i - smooth]
                buf.append(acc / smooth)
            raw = buf
        out = []
        for i, v in enumerate(raw):
            t = i / self.RATE
            env = math.sin(math.pi * t / dur) if swell else math.exp(-t * decay)
            out.append(v * env * vol * (1.6 if smooth > 1 else 1))
        return out

    def mix(self, parts):
        end = max(int(off * self.RATE) + len(s) for off, s in parts)
        buf = [0.0] * end
        for off, s in parts:
            o = int(off * self.RATE)
            for i, v in enumerate(s):
                buf[o + i] += v
        return buf

    def write(self, name, samples):
        path = os.path.join(self.dir, name + ".wav")
        with wave.open(path + ".tmp", "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(self.RATE)
            w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, v)) * 30000))
                                   for v in samples))
        os.replace(path + ".tmp", path)

    def names(self):
        return (["dice", "step", "coin", "lose", "event", "item", "shop", "star", "warp",
                 "turn", "yourturn", "minigame", "tick", "go", "stop", "click", "right",
                 "wrong", "beep", "win", "nostar", "gull", "icecream", "treasure", "wind",
                 "splash", "whirl", "charity", "gift", "powerup", "magnet", "bell", "cheer",
                 "round", "frenzy", "blip", "welcome"] +
                ["note_" + k for k in NOTE_FREQ] + [f"p{i}" for i in range(25)])

    def make_all(self):
        os.makedirs(self.dir, exist_ok=True)
        if all(os.path.exists(os.path.join(self.dir, n + ".wav")) for n in self.names()):
            return
        m, t, nz = self.mix, self.tone, self.noise
        clicks, at = [], 0.0
        for k in range(9):
            clicks.append((at, nz(0.03, 0.55, 90)))
            clicks.append((at, t(200 + 50 * (k % 3), 0.03, 0.25, "square", 60)))
            at += 0.04 + k * 0.012
        self.write("dice", m(clicks))
        self.write("step", m([(0, t(520, 0.09, 0.35, "tri", 30, 700)), (0, nz(0.03, 0.15, 80, 6))]))
        self.write("coin", m([(0, t(988, 0.08, 0.3, "square", 20)), (0.08, t(1319, 0.4, 0.3, "square", 7))]))
        self.write("lose", m([(0, t(494, 0.18, 0.3, "square", 8, 440)),
                              (0.16, t(392, 0.18, 0.3, "square", 8, 349)),
                              (0.32, t(330, 0.4, 0.3, "square", 5, 262))]))
        self.write("event", m([(i * 0.09, t(f, 0.2, 0.25, "tri", 10))
                               for i, f in enumerate([523, 784, 659, 1047, 784, 1319])]))
        self.write("item", m([(0, t(660, 0.12, 0.3, "sine", 10)), (0.1, t(880, 0.12, 0.3, "sine", 10)),
                              (0.2, t(1175, 0.35, 0.3, "sine", 6))]))
        self.write("shop", m([(0, t(1568, 0.6, 0.25, "sine", 5)), (0.12, t(1319, 0.7, 0.25, "sine", 5))]))
        self.write("star", m([(i * 0.11, t(f, 0.45, 0.28, "tri", 4))
                              for i, f in enumerate([523, 659, 784, 1047, 1319, 1568])] +
                             [(0.7, t(1047, 1.0, 0.25, "tri", 2)), (0.7, t(1319, 1.0, 0.2, "tri", 2)),
                              (0.7, t(1568, 1.0, 0.2, "tri", 2))]))
        self.write("nostar", m([(0, t(392, 0.3, 0.3, "tri", 5)), (0.25, t(330, 0.5, 0.3, "tri", 4))]))
        self.write("warp", m([(0, t(300, 0.7, 0.3, "sine", 2, 1500)), (0, nz(0.7, 0.15, 0, 20, swell=True))]))
        self.write("turn", t(660, 0.45, 0.25, "sine", 6))
        self.write("yourturn", m([(0, t(660, 0.3, 0.3, "sine", 7)), (0.14, t(880, 0.5, 0.3, "sine", 5))]))
        self.write("minigame", m([(i * 0.14, t(f, 0.3, 0.28, "square", 6))
                                  for i, f in enumerate([392, 392, 523, 392, 659, 784])]))
        self.write("tick", t(880, 0.12, 0.35, "sine", 18))
        self.write("go", m([(0, t(1319, 0.5, 0.4, "square", 5)), (0, t(1760, 0.5, 0.2, "sine", 5))]))
        self.write("stop", m([(0, t(880, 0.25, 0.35, "square", 6)), (0.22, t(440, 0.5, 0.35, "square", 5))]))
        self.write("click", m([(0, nz(0.02, 0.4, 120)), (0, t(1200, 0.03, 0.2, "sine", 80))]))
        self.write("right", m([(0, t(784, 0.12, 0.3, "sine", 12)), (0.1, t(1047, 0.3, 0.3, "sine", 8))]))
        self.write("wrong", m([(0, t(150, 0.45, 0.35, "square", 4)), (0, t(156, 0.45, 0.3, "square", 4))]))
        self.write("beep", t(1000, 0.07, 0.4, "sine", 25))
        self.write("win", m([(i * 0.13, t(f, 0.5, 0.3, "tri", 4))
                             for i, f in enumerate([523, 659, 784, 1047, 784, 1047])] +
                            [(0.8, t(1047, 0.9, 0.25, "tri", 2)), (0.8, t(659, 0.9, 0.2, "tri", 2))]))
        # event and item sounds
        self.write("gull", m([(i * 0.22, t(1800, 0.18, 0.25, "square", 6, 1100)) for i in range(3)] +
                             [(0, nz(0.6, 0.08, 4, 4))]))
        self.write("icecream", m([(i * 0.15, t(f, 0.22, 0.25, "sine", 8))
                                  for i, f in enumerate([784, 988, 1175, 988, 784, 988, 1175, 1568])]))
        self.write("treasure", m([(0, t(110, 0.35, 0.3, "square", 6, 70)), (0, nz(0.3, 0.25, 10, 8))] +
                                 [(0.3 + i * 0.06, t(988 + 120 * (i % 4), 0.15, 0.2, "square", 18))
                                  for i in range(10)] +
                                 [(0.95, t(f, 0.7, 0.2, "tri", 3)) for f in (784, 988, 1175)]))
        self.write("wind", nz(1.0, 0.5, 0, 30, swell=True))
        self.write("splash", m([(0, nz(0.5, 0.5, 9, 3)), (0, t(200, 0.5, 0.2, "sine", 4, 90)),
                                (0.35, t(400, 0.6, 0.25, "sine", 3, 1600))]))
        self.write("whirl", m([(i * 0.07, t(400 + 90 * i, 0.12, 0.2, "tri", 10, 600 + 90 * i))
                               for i in range(10)] + [(0, nz(0.8, 0.12, 0, 15, swell=True))]))
        self.write("charity", m([(i * 0.08, t(f, 0.6, 0.18, "sine", 4))
                                 for i, f in enumerate([523, 659, 784, 1047, 1319])]))
        self.write("gift", m([(i * 0.05, t(1400 + 160 * (i % 5), 0.25, 0.15, "sine", 9))
                              for i in range(12)] + [(0.6, t(1760, 0.6, 0.2, "tri", 4))]))
        self.write("powerup", m([(i * 0.06, t(330 * 2 ** (i / 6), 0.12, 0.25, "square", 12))
                                 for i in range(12)]))
        self.write("magnet", m([(0, t(120, 0.6, 0.3, "square", 3, 600)), (0.5, t(1319, 0.3, 0.25, "square", 10)),
                                (0.58, t(1568, 0.35, 0.25, "square", 8))]))
        self.write("bell", m([(0, t(880, 1.2, 0.3, "sine", 2.5)), (0, t(2200, 0.8, 0.12, "sine", 4)),
                              (0, t(3350, 0.5, 0.06, "sine", 6))]))
        self.write("cheer", m([(0, nz(1.6, 0.45, 0, 12, swell=True))] +
                              [(0.2 + 0.25 * i, t(1800 + 300 * (i % 2), 0.25, 0.1, "sine", 3, 2600))
                               for i in range(4)] +
                              [(0.1 + 0.11 * i, nz(0.03, 0.25, 80)) for i in range(12)]))
        self.write("round", m([(0, t(196, 1.4, 0.3, "sine", 2)), (0, t(392, 1.2, 0.15, "sine", 2.5)),
                               (0, t(587, 0.9, 0.08, "sine", 3))]))
        self.write("frenzy", m([(i * 0.18, t(880 if i % 2 == 0 else 660, 0.16, 0.3, "square", 3))
                                for i in range(8)]))
        self.write("blip", t(1500, 0.05, 0.25, "sine", 40))
        self.write("welcome", m([(0, t(1319, 0.4, 0.25, "sine", 5)), (0.15, t(1047, 0.4, 0.25, "sine", 5)),
                                 (0.3, t(1568, 0.6, 0.25, "sine", 4))]))
        for k, f in NOTE_FREQ.items():
            self.write("note_" + k, t(f, 0.4, 0.35, "tri", 5))
        for i in range(25):
            self.write(f"p{i}", t(220 * 2 ** (i / 12), 0.45, 0.35, "tri", 3, attack=0.02))

    def play(self, name):
        if not (self.ok and self.enabled and name):
            return
        pb = Gst.ElementFactory.make("playbin", None)
        if pb is None:
            return
        pb.set_property("uri", GLib.filename_to_uri(os.path.join(self.dir, name + ".wav"), None))
        bus = pb.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self.on_message, pb)
        self.playing.append(pb)
        pb.set_state(Gst.State.PLAYING)

    def on_message(self, bus, msg, pb):
        if msg.type in (Gst.MessageType.EOS, Gst.MessageType.ERROR):
            pb.set_state(Gst.State.NULL)
            bus.remove_signal_watch()
            if pb in self.playing:
                self.playing.remove(pb)


def screen_reader_running():
    try:
        return subprocess.run(["pgrep", "-x", "orca"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0
    except OSError:
        return False


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------
CONFIG = os.path.join(GLib.get_user_config_dir(), "dice-dash-party", "settings.json")
DEFAULTS = {"speech": True, "speak_focus": None, "sounds": True, "large": False,
            "contrast": False, "rate": 175, "speed": "Normal", "seats": None,
            "rounds": 10, "bonus": True}


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(CONFIG) as f:
            s.update(json.load(f))
    except (OSError, ValueError):
        pass
    if s["speak_focus"] is None:
        s["speak_focus"] = not screen_reader_running()
    return s


def save_settings(s):
    try:
        os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
        with open(CONFIG, "w") as f:
            json.dump(s, f, indent=1)
    except OSError:
        pass


# --------------------------------------------------------------------------
# Minigames. People play them one after another on the same keyboard.
# --------------------------------------------------------------------------
class Minigame:
    kind = ""
    title = ""
    rules = ""
    low_better = False

    def __init__(self, app, player):
        self.app = app
        self.p = player
        self.alive = True
        self.rng = random.Random()

    def after(self, ms, fn, wait_speech=False):
        def run():
            if self.alive:
                fn()
        self.app.later(run, ms, wait_speech)

    def status(self, text, speak=True, urgent=False):
        self.app.mg_status.set_text(text)
        self.app.last_msg = text
        if speak:
            self.app.say(text, urgent)

    def play(self, name):
        self.app.sounds.play(name)

    def redraw(self):
        self.app.mg_area.queue_draw()

    def finish(self, score):
        if self.alive:
            self.alive = False
            self.app.mg_finished(self, score)

    def start(self):
        pass

    def key(self, name):
        return False

    def release(self, name):
        pass

    def draw(self, cr, w, h, colors):
        pass

    @staticmethod
    def fmt(score):
        return str(score)


class QuickDraw(Minigame):
    kind = "quick"
    title = "Quick Draw"
    low_better = True
    TRIES = 3
    rules = ("Wait for the GO sound, then press Space as fast as you can. "
             "You get 3 tries and your average time counts. Pressing too soon costs "
             "a 1 second penalty. Fastest time wins.")

    def start(self):
        self.times = []
        self.state = "idle"
        self.try_id = 0
        self.next_try()

    def next_try(self):
        self.state = "idle"
        self.redraw()
        self.status(f"Try {len(self.times) + 1} of {self.TRIES}. Wait for it.")
        self.after(300, self.arm, wait_speech=True)

    def arm(self):
        self.state = "wait"
        self.try_id += 1
        tid = self.try_id
        self.redraw()
        self.after(self.rng.randint(1500, 4000), lambda: self.go(tid))

    def go(self, tid):
        if self.state != "wait" or tid != self.try_id:
            return
        self.state = "go"
        self.t0 = GLib.get_monotonic_time()
        self.play("go")
        self.status("GO!", speak=False)
        self.redraw()
        self.after(2000, lambda: self.too_slow(tid))

    def too_slow(self, tid):
        if self.state == "go" and tid == self.try_id:
            self.record(1500, "Too slow! That counts as 1500 milliseconds.")

    def record(self, ms, text):
        self.times.append(ms)
        self.state = "done"
        self.redraw()
        self.status(text, urgent=True)
        if len(self.times) >= self.TRIES:
            avg = int(sum(self.times) / len(self.times))
            self.after(400, lambda: self.finish(avg), wait_speech=True)
        else:
            self.after(600, self.next_try, wait_speech=True)

    def key(self, name):
        if name not in ("space", "Return", "KP_Enter"):
            return False
        if self.state == "wait":
            self.play("wrong")
            self.record(1000, "Too soon! 1 second penalty.")
        elif self.state == "go":
            ms = int((GLib.get_monotonic_time() - self.t0) / 1000)
            self.play("click")
            self.record(ms, f"{ms} milliseconds.")
        return True

    def draw(self, cr, w, h, colors):
        col = {"wait": (0.85, 0.2, 0.2), "go": (0.2, 0.85, 0.3)}.get(self.state, (0.5, 0.5, 0.5))
        r = min(w, h) * 0.32
        cr.set_source_rgb(*col)
        cr.arc(w / 2, h / 2, r, 0, 2 * math.pi)
        cr.fill()
        text = {"wait": "WAIT", "go": "GO!"}.get(self.state, "")
        draw_center_text(cr, w / 2, h / 2, text, r * 0.5, (1, 1, 1))

    @staticmethod
    def fmt(score):
        return f"{score} milliseconds"


class MashMania(Minigame):
    kind = "mash"
    title = "Mash Mania"
    SECONDS = 5
    rules = ("After three ticks and the GO sound, press Space as many times as you can "
             "in 5 seconds. Holding the key down does not count. Most presses wins.")

    def start(self):
        self.state = "count"
        self.count = 0
        self.down = False
        self.ticks = 0
        self.status("Get ready.")
        self.after(300, self.tick, wait_speech=True)

    def tick(self):
        if self.ticks < 3:
            self.ticks += 1
            self.play("tick")
            self.app.mg_status.set_text(str(4 - self.ticks))
            self.redraw()
            self.after(650, self.tick)
            return
        self.state = "go"
        self.play("go")
        self.app.mg_status.set_text("GO! Press Space!")
        self.redraw()
        self.after(self.SECONDS * 1000, self.stop)

    def stop(self):
        self.state = "done"
        self.play("stop")
        self.redraw()
        self.status(f"Time! {plural(self.count, 'press')}.", urgent=True)
        self.after(400, lambda: self.finish(self.count), wait_speech=True)

    def key(self, name):
        if name != "space":
            return name in ("Return", "KP_Enter")
        if self.state == "go" and not self.down:
            self.count += 1
            if self.count % 2 == 0:
                self.play("click")
            self.app.mg_status.set_text(f"{self.count}")
            self.redraw()
        self.down = True
        return True

    def release(self, name):
        if name == "space":
            self.down = False

    def draw(self, cr, w, h, colors):
        bar_w = w * 0.8
        fill = min(1.0, self.count / 50)
        cr.set_source_rgb(0.3, 0.3, 0.3)
        cr.rectangle(w * 0.1, h * 0.4, bar_w, h * 0.2)
        cr.fill()
        cr.set_source_rgb(0.98, 0.7, 0.1)
        cr.rectangle(w * 0.1, h * 0.4, bar_w * fill, h * 0.2)
        cr.fill()
        draw_center_text(cr, w / 2, h * 0.25, str(self.count), h * 0.12, colors["fg"])

    @staticmethod
    def fmt(score):
        return plural(score, "press")


class EchoNotes(Minigame):
    kind = "echo"
    title = "Echo Notes"
    MAX = 20
    rules = ("Listen to a tune of notes, then play it back with the arrow keys. "
             "Up is the highest note, then Right, then Left, and Down is the lowest. "
             "Each time you get it right, the tune grows by one note. "
             "The longest tune you repeat is your score.")

    def start(self):
        self.seq = [self.rng.choice(list(NOTE_FREQ)) for _ in range(2)]
        self.lit = None
        self.best = 0
        self.state = "idle"
        self.status("Here are the four notes.")
        self.after(200, lambda: self.demo(list(NOTE_FREQ)), wait_speech=True)

    def demo(self, keys):
        if not keys:
            self.after(700, self.listen)
            return
        k = keys[0]
        self.light(k)
        self.app.say(k)
        self.after(750, lambda: self.demo(keys[1:]), wait_speech=True)

    def light(self, k):
        self.lit = k
        self.play("note_" + k)
        if not (self.app.sounds.ok and self.app.sounds.enabled) and self.state == "listen":
            self.app.say(k)
        self.redraw()

        def off(k=k):
            if self.lit == k:
                self.lit = None
                self.redraw()
        self.after(350, off)

    def listen(self):
        self.state = "listen"
        self.status(f"Listen: {plural(len(self.seq), 'note')}.")
        self.after(300, lambda: self.play_seq(0), wait_speech=True)

    def play_seq(self, i):
        if i >= len(self.seq):
            self.state = "repeat"
            self.idx = 0
            self.status("Your turn.", urgent=False)
            self.arm_timeout()
            return
        self.light(self.seq[i])
        self.after(600, lambda: self.play_seq(i + 1))

    def arm_timeout(self):
        self.wait_id = getattr(self, "wait_id", 0) + 1
        wid = self.wait_id
        self.after(10000, lambda: self.timeout(wid))

    def timeout(self, wid):
        if self.state == "repeat" and wid == self.wait_id:
            self.fail("Time is up.")

    def fail(self, why):
        self.state = "done"
        self.play("wrong")
        self.status(f"{why} You repeated {plural(self.best, 'note')}.", urgent=True)
        self.after(400, lambda: self.finish(self.best), wait_speech=True)

    def key(self, name):
        if name not in NOTE_FREQ:
            return name in ("space", "Return", "KP_Enter")
        if self.state != "repeat":
            return True
        self.light(name)
        if name != self.seq[self.idx]:
            self.fail(f"Oops, that should have been {self.seq[self.idx]}.")
            return True
        self.idx += 1
        self.arm_timeout()
        if self.idx == len(self.seq):
            self.best = len(self.seq)
            self.state = "idle"
            if self.best >= self.MAX:
                self.play("win")
                self.status("Perfect! You repeated the longest tune.")
                self.after(400, lambda: self.finish(self.best), wait_speech=True)
                return True
            self.seq.append(self.rng.choice(list(NOTE_FREQ)))
            self.after(350, lambda: (self.play("right"), self.after(700, self.listen)))
        return True

    def draw(self, cr, w, h, colors):
        cx, cy = w / 2, h / 2
        s = min(w, h) * 0.17
        spots = {"Up": (cx, cy - s * 1.3), "Down": (cx, cy + s * 1.3),
                 "Left": (cx - s * 1.3, cy), "Right": (cx + s * 1.3, cy)}
        hues = {"Up": (0.95, 0.3, 0.3), "Right": (0.95, 0.75, 0.1),
                "Left": (0.2, 0.75, 0.35), "Down": (0.25, 0.5, 0.95)}
        arrows = {"Up": "↑", "Down": "↓", "Left": "←", "Right": "→"}
        for k, (x, y) in spots.items():
            r, g, b = hues[k]
            if self.lit != k:
                r, g, b = r * 0.35, g * 0.35, b * 0.35
            cr.set_source_rgb(r, g, b)
            cr.arc(x, y, s * 0.6, 0, 2 * math.pi)
            cr.fill()
            draw_center_text(cr, x, y, arrows[k], s * 0.6, (1, 1, 1))

    @staticmethod
    def fmt(score):
        return plural(score, "note")


class BeepCounter(Minigame):
    kind = "beeps"
    title = "Beep Counter"
    ROUNDS = 4
    rules = ("Count the quick beeps, then type how many you heard with a number key "
             "from 1 to 9. There are 4 rounds. The most correct answers wins.")

    def start(self):
        self.round = 0
        self.correct = 0
        self.flash = False
        self.next_round()

    def next_round(self):
        self.round += 1
        self.state = "listen"
        self.n = self.rng.randint(3, 9)
        self.status(f"Round {self.round} of {self.ROUNDS}. Count the beeps.")
        self.after(400, lambda: self.beep(0), wait_speech=True)

    def beep(self, i):
        if i >= self.n:
            self.state = "answer"
            self.status("How many beeps?")
            return
        self.play("beep")
        self.flash = True
        self.redraw()

        def off():
            self.flash = False
            self.redraw()
        self.after(90, off)
        self.after(self.rng.randint(200, 420), lambda: self.beep(i + 1))

    def key(self, name):
        digit = name[3:] if name.startswith("KP_") else name
        if not (len(digit) == 1 and digit in "123456789"):
            return name in ("space", "Return", "KP_Enter")
        if self.state != "answer":
            return True
        guess = int(digit)
        self.state = "idle"
        if guess == self.n:
            self.correct += 1
            self.play("right")
            text = f"Yes, {self.n}!"
        else:
            self.play("wrong")
            text = f"No, it was {self.n}."
        if self.round >= self.ROUNDS:
            self.status(f"{text} You got {self.correct} of {self.ROUNDS}.", urgent=True)
            self.after(400, lambda: self.finish(self.correct), wait_speech=True)
        else:
            self.status(text, urgent=True)
            self.after(500, self.next_round, wait_speech=True)
        return True

    def draw(self, cr, w, h, colors):
        r = min(w, h) * 0.3
        cr.set_source_rgb(*((1.0, 0.9, 0.2) if self.flash else (0.3, 0.3, 0.3)))
        cr.arc(w / 2, h / 2, r, 0, 2 * math.pi)
        cr.fill()
        draw_center_text(cr, w / 2, h / 2, f"{self.correct}", r * 0.5,
                         (0.1, 0.1, 0.1) if self.flash else (1, 1, 1))

    @staticmethod
    def fmt(score):
        return f"{score} right"


class HighLow(Minigame):
    kind = "pitch"
    title = "High or Low"
    ROUNDS = 8
    GAPS = [7, 5, 4, 3, 3, 2, 2, 1]
    rules = ("You hear two notes. If the second note is higher, press Up. If it is lower, "
             "press Down. The notes get closer together each round. "
             "8 rounds, the most correct answers wins.")

    def start(self):
        self.round = 0
        self.correct = 0
        self.which = None
        self.next_round()

    def next_round(self):
        self.round += 1
        gap = self.GAPS[self.round - 1]
        self.a = self.rng.randint(gap, 24 - gap)
        self.b = self.a + gap if self.rng.random() < 0.5 else self.a - gap
        self.state = "listen"
        self.status(f"Round {self.round} of {self.ROUNDS}.")
        self.after(300, self.first, wait_speech=True)

    def first(self):
        self.play(f"p{self.a}")
        self.which = "a"
        self.redraw()
        self.after(750, self.second)

    def second(self):
        self.play(f"p{self.b}")
        self.which = "b"
        self.redraw()
        self.after(500, self.ask)

    def ask(self):
        self.state = "answer"
        self.which = None
        self.redraw()
        self.status("Higher or lower?")

    def key(self, name):
        if name not in ("Up", "Down", "h", "l"):
            return name in ("space", "Return", "KP_Enter", "Left", "Right")
        if self.state != "answer":
            return True
        self.state = "idle"
        higher = name in ("Up", "h")
        if higher == (self.b > self.a):
            self.correct += 1
            self.play("right")
            text = "Correct, " + ("higher." if self.b > self.a else "lower.")
        else:
            self.play("wrong")
            text = "No, it was " + ("higher." if self.b > self.a else "lower.")
        if self.round >= self.ROUNDS:
            self.status(f"{text} You got {self.correct} of {self.ROUNDS}.", urgent=True)
            self.after(400, lambda: self.finish(self.correct), wait_speech=True)
        else:
            self.status(text, urgent=True)
            self.after(400, self.next_round, wait_speech=True)
        return True

    def draw(self, cr, w, h, colors):
        for i, (tag, note) in enumerate((("a", self.a), ("b", self.b))):
            x = w * (0.33 + 0.34 * i)
            if self.which != tag:
                cr.set_source_rgb(0.35, 0.35, 0.35)
                y = h * 0.5
            else:
                cr.set_source_rgb(0.98, 0.6, 0.15)
                y = h * (0.8 - 0.6 * note / 24)
            cr.arc(x, y, min(w, h) * 0.08, 0, 2 * math.pi)
            cr.fill()
        draw_center_text(cr, w / 2, h * 0.08, "Up = higher    Down = lower", h * 0.05, colors["fg"])

    @staticmethod
    def fmt(score):
        return f"{score} right"


MINIGAMES = [QuickDraw, MashMania, EchoNotes, BeepCounter, HighLow]
MG_BY_KEY = {m.kind: m for m in MINIGAMES}


def draw_center_text(cr, x, y, text, size, rgb):
    if not text:
        return
    cr.set_source_rgb(*rgb)
    cr.select_font_face("Sans", 0, 1)
    cr.set_font_size(max(6, size))
    ext = cr.text_extents(text)
    cr.move_to(x - ext.width / 2 - ext.x_bearing, y - ext.height / 2 - ext.y_bearing)
    cr.show_text(text)
    cr.new_path()


HELP = """HOW TO PLAY DICE DASH PARTY

Race around the Sunny Boardwalk. Buy stars with coins. The player with the
most stars at the end wins. Coins break ties.

EACH ROUND
Every player takes a turn: use an item if you like, roll the dice (1 to 10),
and move that many spaces. When you pass or land on the STAR space and have
20 coins, you may buy the star. The star then moves somewhere new.
After everyone has moved, all players play a minigame. 1st place gets 10
coins, 2nd gets 5, 3rd gets 2.
In the last 3 rounds (Final Frenzy) blue and red spaces count double.

SPACES (32 in a loop, Start is space 1)
Blue  +3 coins        Red   -3 coins       Event  a surprise
Item  a free item     Shop  buy items      Start  nothing happens

ITEMS (you can carry 3; use them before rolling)
Double Dice 5 coins: roll two dice.      Triple Dice 10 coins: roll three dice.
Star Warp 12 coins: jump to just before the star.
Coin Magnet 8 coins: pull 5 coins from the richest other player.
Swap Bell 10 coins: swap places with a random other player.

MINIGAMES (played one person at a time on the same keyboard)
Quick Draw: press Space as soon as you hear GO.
Mash Mania: press Space as many times as you can in 5 seconds.
Echo Notes: repeat a growing tune with the arrow keys.
Beep Counter: count the beeps and type the number.
High or Low: is the second note higher (Up) or lower (Down)?

BONUS STARS (if turned on): Minigame Star for most minigame wins, Rich Star
for most coins held at one time, Surprise Star for most event spaces.

KEYS ON THE BOARD
R or Space  roll the dice (Space presses the focused button)
I  use an item          Y / N  yes or no         1 to 5  choose from a list
Escape  cancel / stop speaking
Left / Right arrows  explore the board one space at a time
Page Up / Page Down  jump 8 spaces          Home  back to the current player
W  where is the star    S  scores             T  whose turn and the round
P  where all players are                      M  my items and coins
Full stop  repeat the last message            F1 or H  this help
F2 speech on or off     F3 sounds on or off   F4 speak focused buttons
F5 / F6 slower or faster voice                F7 large text   F8 high contrast
F9 game speed           Ctrl+N new game       Ctrl+Q quit
Tab moves between buttons. Space or Enter presses them.
"""


# --------------------------------------------------------------------------
# The window
# --------------------------------------------------------------------------
class DiceDashParty(Gtk.Window):
    def __init__(self):
        super().__init__(title=APP_NAME)
        self.set_default_size(1200, 780)
        self.set_icon_name("applications-games")
        self.maximize()
        self.settings = load_settings()
        self.speaker = Speaker()
        self.sounds = Sounds()
        self.apply_settings()
        GLib.timeout_add(60, self.speaker.pump)

        self.game = None
        self.gen = 0
        self.actions = []
        self.cursor = None
        self.dice = []
        self.mg = None
        self.mg_kind = None
        self.mg_queue = []
        self.mg_scores = {}
        self.quiet_focus = False
        self.last_msg = ""
        self.css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), self.css,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self.stack = Gtk.Stack()
        self.add(self.stack)
        self.stack.add_named(self.build_setup(), "setup")
        self.stack.add_named(self.build_game(), "game")
        self.stack.add_named(self.build_minigame(), "minigame")
        self.stack.add_named(self.build_end(), "end")
        self.apply_style()

        self.connect("key-press-event", self.on_key)
        self.connect("key-release-event", self.on_key_release)
        self.connect("delete-event", self.on_quit)
        self.connect("set-focus", self.on_set_focus)
        self.show_all()
        self.update_seats()
        self.stack.set_visible_child_name("setup")
        self.start_button.grab_focus()
        GLib.timeout_add(400, self.welcome)

    # ------------------------------------------------------------------ util
    def welcome(self):
        self.say("Welcome to Dice Dash Party! Choose the players, then press Start game. "
                 "Press F1 at any time for help.", urgent=True)
        return False

    def say(self, text, urgent=False):
        self.speaker.say(text, urgent)

    def apply_settings(self):
        s = self.settings
        self.speaker.enabled = s["speech"]
        self.speaker.rate = s["rate"]
        self.sounds.enabled = s["sounds"]

    def apply_style(self):
        s = self.settings
        size = 17 if s["large"] else 12
        css = "* { font-size: %dpt; }\n" % size
        css += ".heading { font-size: %dpt; font-weight: bold; }\n" % (size + 8)
        css += ".big { font-size: %dpt; font-weight: bold; }\n" % (size + 4)
        css += ".huge { font-size: %dpt; font-weight: bold; }\n" % (size + 18)
        css += "*:focus { outline-width: 3px; outline-style: solid; outline-offset: 1px; }\n"
        if s["contrast"]:
            css += ("window, box, grid, stack, frame, scrolledwindow, viewport, textview, "
                    "textview text, label, checkbutton {"
                    " background-color: #000; color: #ff0; }\n"
                    "button, combobox button, entry { background-image: none; "
                    "background-color: #000; color: #ff0; border: 2px solid #ff0; }\n"
                    "*:focus { outline-color: #0ff; }\n"
                    "button:disabled, button:disabled label { color: #777; border-color: #555; }\n")
        self.css.load_from_data(css.encode())
        if hasattr(self, "side"):
            self.side.set_size_request(560 if s["large"] else 440, -1)
            self.board.queue_draw()
            self.mg_area.queue_draw()

    def colors(self):
        if self.settings["contrast"]:
            return {"bg": (0, 0, 0), "fg": (1, 1, 0), "line": (1, 1, 0)}
        return {"bg": (0.97, 0.93, 0.80), "fg": (0.1, 0.1, 0.15), "line": (0.2, 0.2, 0.25)}

    @staticmethod
    def name_of(widget, name, description=None):
        acc = widget.get_accessible()
        if acc is not None:
            acc.set_name(name)
            if description:
                acc.set_description(description)

    def describe(self, w):
        acc = w.get_accessible()
        name = acc.get_name() if acc is not None else ""
        if isinstance(w, Gtk.ToggleButton):
            label = name or (w.get_label() or "").replace("_", "")
            return f"{label}, check box, {'checked' if w.get_active() else 'not checked'}"
        if isinstance(w, Gtk.Button):
            label = (w.get_label() or "").replace("_", "") or name
            return label + ", button"
        if isinstance(w, Gtk.Entry):
            return f"{name}, edit text, {w.get_text() or 'blank'}"
        if isinstance(w, Gtk.TextView):
            return f"{name}. Use the arrow keys to read."
        return name or ""

    def focus(self, widget, silent=False):
        """Move focus from code: its spoken name waits for the current message."""
        if silent:
            speak = self.settings["speak_focus"]
            self.settings["speak_focus"] = False
        self.quiet_focus = True
        widget.grab_focus()
        self.quiet_focus = False
        if silent:
            self.settings["speak_focus"] = speak

    def on_set_focus(self, window, widget):
        if widget is None or not self.settings["speak_focus"]:
            return
        parent = widget.get_parent()
        if isinstance(parent, Gtk.ComboBox):
            widget = parent
        if isinstance(widget, Gtk.ComboBoxText):
            acc = widget.get_accessible()
            name = acc.get_name() if acc else ""
            self.say(f"{name}, {widget.get_active_text()}, combo box", urgent=not self.quiet_focus)
            return
        text = self.describe(widget)
        if text:
            self.say(text, urgent=not self.quiet_focus)

    def combo(self, items, name, active=0):
        c = Gtk.ComboBoxText()
        for it in items:
            c.append_text(str(it))
        c.set_active(active)
        self.name_of(c, name)
        c.connect("changed", self.on_combo_changed)
        return c

    def on_combo_changed(self, c):
        if self.settings["speak_focus"] and (c.has_focus() or any(
                ch.has_focus() for ch in c.get_children())):
            self.say(c.get_active_text() or "", urgent=True)

    def button(self, label, cb):
        b = Gtk.Button.new_with_mnemonic(label)
        b.connect("clicked", lambda *_: cb())
        return b

    def later(self, fn, delay=None, wait_speech=True):
        """Run fn after a pause (and, if asked, after the voice has finished)."""
        gen = self.gen
        if delay is None:
            delay = SPEEDS.get(self.settings["speed"], 800)
        start = GLib.get_monotonic_time()

        def tick():
            if gen != self.gen:
                return False
            if (GLib.get_monotonic_time() - start) / 1000 < delay:
                return True
            if wait_speech and self.settings["speech"] and self.speaker.busy():
                return True
            fn()
            return False
        GLib.timeout_add(30, tick)

    def announce(self, text, sound=None, urgent=False):
        if sound:
            self.sounds.play(sound)
        self.msg_label.set_text(text)
        self.last_msg = text
        self.log_add(text)
        self.say(text, urgent)

    def log_add(self, text):
        buf = self.log_view.get_buffer()
        buf.insert(buf.get_end_iter(), text + "\n")
        self.log_view.scroll_to_mark(buf.get_insert(), 0, False, 0, 0)
        buf.place_cursor(buf.get_end_iter())

    def set_actions(self, actions, focus=True):
        """actions: list of (label, keys, callback). Builds buttons and key commands."""
        self.actions = actions
        for c in self.action_box.get_children():
            self.action_box.remove(c)
        first = None
        for label, keys, cb in actions:
            b = self.button(label, cb)
            self.action_box.pack_start(b, False, False, 0)
            first = first or b
        self.action_box.show_all()
        if focus and first is not None and self.stack.get_visible_child_name() == "game":
            self.focus(first)
        elif first is None:
            self.focus(self.board, silent=True)

    # ------------------------------------------------------------------ setup
    def build_setup(self):
        outer = Gtk.ScrolledWindow()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin=24)
        outer.add(box)
        title = Gtk.Label(label="Dice Dash Party", xalign=0)
        title.get_style_context().add_class("heading")
        box.pack_start(title, False, False, 0)
        intro = Gtk.Label(xalign=0, wrap=True, label=(
            "A party board game for 1 to 4 players. Roll the dice, collect coins, buy stars "
            "and play a minigame after every round. People take turns at this keyboard; "
            "computer players fill the other seats. Press F1 for help and all the keys."))
        box.pack_start(intro, False, False, 0)

        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        box.pack_start(grid, False, False, 0)
        for col, text in enumerate(["Seat", "Who plays", "Character", "Name"]):
            lab = Gtk.Label(label=text, xalign=0)
            lab.get_style_context().add_class("big")
            grid.attach(lab, col, 0, 1, 1)
        saved = self.settings.get("seats") or []
        self.seats = []
        for i in range(4):
            sv = saved[i] if i < len(saved) else {}
            default_level = 0 if i == 0 else 2
            grid.attach(Gtk.Label(label=f"Player {i + 1}", xalign=0), 0, i + 1, 1, 1)
            who_items = LEVELS if i < 2 else SEAT_CHOICES
            who = self.combo(who_items, f"Player {i + 1}, who plays",
                             min(sv.get("level", default_level), len(who_items) - 1))
            char = self.combo([f"{n} {w}" for n, w, _ in CHARACTERS],
                              f"Player {i + 1}, character", sv.get("char", i))
            entry = Gtk.Entry()
            entry.set_text(sv.get("name", ""))
            entry.set_placeholder_text("Character name")
            self.name_of(entry, f"Player {i + 1}, name")
            who.connect("changed", lambda *_: self.update_seats())
            grid.attach(who, 1, i + 1, 1, 1)
            grid.attach(char, 2, i + 1, 1, 1)
            grid.attach(entry, 3, i + 1, 1, 1)
            self.seats.append((who, char, entry))

        row = Gtk.Box(spacing=12)
        row.pack_start(Gtk.Label(label="Rounds:"), False, False, 0)
        self.rounds_combo = self.combo(ROUND_CHOICES, "Number of rounds",
                                       ROUND_CHOICES.index(self.settings["rounds"])
                                       if self.settings["rounds"] in ROUND_CHOICES else 1)
        row.pack_start(self.rounds_combo, False, False, 0)
        box.pack_start(row, False, False, 0)
        self.bonus_check = Gtk.CheckButton.new_with_mnemonic("_Bonus stars at the end of the game")
        self.bonus_check.set_active(self.settings["bonus"])
        box.pack_start(self.bonus_check, False, False, 0)

        opts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        frame = Gtk.Frame(label="Options")
        frame.add(opts)
        box.pack_start(frame, False, False, 0)
        self.opt_checks = {}
        for key, label in (("speech", "Built-in _voice reads the game (F2)"),
                           ("sounds", "Sound _effects (F3)"),
                           ("speak_focus", "Voice speaks the _focused button (F4)"),
                           ("large", "_Large text (F7)"),
                           ("contrast", "_High contrast (F8)")):
            cb = Gtk.CheckButton.new_with_mnemonic(label)
            cb.set_active(bool(self.settings[key]))
            cb.connect("toggled", self.on_option, key)
            opts.pack_start(cb, False, False, 0)
            self.opt_checks[key] = cb
        opts.pack_start(app_voices.voice_row(before=self.speaker.stop, get_rate=lambda: self.speaker.rate),
                        False, False, 0)
        srow = Gtk.Box(spacing=12)
        srow.pack_start(Gtk.Label(label="Game speed:"), False, False, 0)
        self.speed_combo = self.combo(list(SPEEDS), "Game speed", list(SPEEDS).index(
            self.settings["speed"]) if self.settings["speed"] in SPEEDS else 1)
        self.speed_combo.connect("changed", lambda c: self.set_setting(
            "speed", c.get_active_text()))
        srow.pack_start(self.speed_combo, False, False, 0)
        opts.pack_start(srow, False, False, 0)

        brow = Gtk.Box(spacing=12)
        self.start_button = self.button("_Start game", self.start_game)
        self.start_button.get_style_context().add_class("big")
        brow.pack_start(self.start_button, False, False, 0)
        brow.pack_start(self.button("Help (F1)", self.show_help), False, False, 0)
        brow.pack_start(self.button("_Quit", self.quit), False, False, 0)
        box.pack_start(brow, False, False, 0)
        return outer

    def update_seats(self):
        for who, char, entry in self.seats:
            on = who.get_active_text() != "Nobody"
            char.set_sensitive(on)
            entry.set_sensitive(on)

    def on_option(self, button, key):
        self.set_setting(key, button.get_active())

    def set_setting(self, key, value):
        self.settings[key] = value
        self.apply_settings()
        self.apply_style()
        save_settings(self.settings)
        if key in self.opt_checks and self.opt_checks[key].get_active() != bool(value):
            self.opt_checks[key].set_active(bool(value))

    def start_game(self, same=False):
        if same and self.game:
            players = [Player(p.name, p.char, p.level) for p in self.game.players]
        else:
            players, used, seats = [], set(), []
            for who, char, entry in self.seats:
                level = who.get_active()
                c = char.get_active()
                name = entry.get_text().strip()
                seats.append({"level": level, "char": c, "name": name})
                if who.get_active_text() == "Nobody":
                    continue
                if c in used:
                    msg = (f"Two players chose {CHARACTERS[c][0]}. "
                           "Please give every player a different character.")
                    self.say(msg, urgent=True)
                    self.error_dialog(msg)
                    char.grab_focus()
                    return
                used.add(c)
                players.append(Player(name or CHARACTERS[c][0], c, level))
            self.settings["seats"] = seats
            self.settings["rounds"] = int(self.rounds_combo.get_active_text())
            self.settings["bonus"] = self.bonus_check.get_active()
            save_settings(self.settings)
        self.gen += 1
        self.game = Game(players, self.settings["rounds"], self.settings["bonus"])
        self.game.rng.shuffle(self.game.players)
        self.cursor = None
        self.dice = []
        self.log_view.get_buffer().set_text("")
        self.stack.set_visible_child_name("game")
        self.refresh()
        names = join_and(p.full_name for p in self.game.players)
        star = self.game.star
        self.announce(f"Welcome to the Sunny Boardwalk! Playing tonight: {names}. "
                      f"{self.game.rounds} rounds. Everyone starts with {START_COINS} coins on "
                      f"the Start space. The star is waiting on space {star + 1}. "
                      f"Turn order: {join_and(p.name for p in self.game.players)}.",
                      "minigame", urgent=True)
        self.later(self.start_round)

    def error_dialog(self, msg):
        d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.ERROR,
                              buttons=Gtk.ButtonsType.OK, text=msg)
        d.run()
        d.destroy()

    # ------------------------------------------------------------------ game screen
    def build_game(self):
        paned = Gtk.Box(spacing=8)
        self.board = Gtk.DrawingArea()
        self.board.set_can_focus(True)
        self.board.set_hexpand(True)
        self.board.set_vexpand(True)
        self.board.connect("draw", self.draw_board)
        self.name_of(self.board, "Game board",
                     "Use Left and Right arrows to explore the spaces.")
        paned.pack_start(self.board, True, True, 0)

        self.side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=10)
        self.turn_label = Gtk.Label(xalign=0, wrap=True)
        self.turn_label.get_style_context().add_class("heading")
        self.side.pack_start(self.turn_label, False, False, 0)
        self.msg_label = Gtk.Label(xalign=0, wrap=True, selectable=False)
        self.msg_label.get_style_context().add_class("big")
        self.side.pack_start(self.msg_label, False, False, 0)
        self.action_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.side.pack_start(self.action_box, False, False, 0)
        self.score_label = Gtk.Label(xalign=0, wrap=True)
        sframe = Gtk.Frame(label="Scores")
        sframe.add(self.score_label)
        self.side.pack_start(sframe, False, False, 0)
        self.log_view = Gtk.TextView(editable=False, wrap_mode=Gtk.WrapMode.WORD,
                                     cursor_visible=True)
        self.name_of(self.log_view, "History")
        sc = Gtk.ScrolledWindow()
        sc.set_vexpand(True)
        sc.add(self.log_view)
        hframe = Gtk.Frame(label="History")
        hframe.add(sc)
        self.side.pack_start(hframe, True, True, 0)
        keys = Gtk.Label(xalign=0, wrap=True, label=(
            "Keys: R roll, I items, arrows explore, W star, S scores, P players, "
            "M my items, full stop repeat, F1 help."))
        self.side.pack_start(keys, False, False, 0)
        paned.pack_start(self.side, False, False, 0)
        return paned

    def refresh(self):
        g = self.game
        if not g:
            return
        p = g.current
        frenzy = "  Final Frenzy!" if g.frenzy() else ""
        self.turn_label.set_text(f"Round {min(g.round, g.rounds)} of {g.rounds}{frenzy}\n"
                                 f"{p.name}'s turn")
        lines = []
        for p in g.players:
            items = ", ".join(p.items) if p.items else "no items"
            lines.append(f"{p.full_name}: {plural(p.stars, 'star')}, "
                         f"{plural(p.coins, 'coin')}, space {p.pos + 1}. {items}")
        self.score_label.set_text("\n".join(lines))
        self.board.queue_draw()

    # ------------------------------------------------------------------ turns
    def start_round(self):
        g = self.game
        g.turn = 0
        text = f"Round {g.round} of {g.rounds}."
        if g.frenzy() and g.round == g.rounds - 2:
            text += " Final Frenzy! Blue and red spaces now count double."
        elif g.round == g.rounds:
            text += " This is the last round!"
        self.refresh()
        self.announce(text, "frenzy" if g.frenzy() and g.round == g.rounds - 2 else "round")
        self.later(self.begin_turn)

    def begin_turn(self):
        g = self.game
        p = g.current
        self.cursor = None
        self.dice = []
        self.refresh()
        d = g.dist_to_star(p.pos)
        items = f" Items: {join_and(p.items)}." if p.items else ""
        text = (f"{p.full_name}'s turn. {plural(p.coins, 'coin')}, {plural(p.stars, 'star')}. "
                f"The star is {plural(d, 'space')} ahead.{items}")
        if p.human:
            self.announce(text, "yourturn")
            self.pre_roll_menu()
        else:
            self.announce(text, "turn")
            self.set_actions([])
            self.later(self.cpu_pre_roll)

    def pre_roll_menu(self):
        p = self.game.current
        acts = [("_Roll the dice (R)", ["r"], self.do_roll)]
        if p.items and self.game.dice_count == 1:
            acts.append(("Use an _item (I)", ["i"], self.item_menu))
        self.set_actions(acts)

    def item_menu(self):
        p = self.game.current
        acts = []
        for n, item in enumerate(p.items, 1):
            acts.append((f"_{n}. {item}: {ITEMS[item][1]}", [str(n), f"kp_{n}"],
                         lambda item=item: self.do_item(item)))
        acts.append(("_Back, don't use an item (Escape)", ["escape"], self.back_to_roll))
        self.say("Choose an item. " + ". ".join(
            f"{n}, {item}: {ITEMS[item][1]}" for n, item in enumerate(p.items, 1)), urgent=True)
        self.set_actions(acts)

    def back_to_roll(self):
        self.say("No item.", urgent=True)
        self.pre_roll_menu()

    def do_item(self, item):
        g = self.game
        msg, snd = g.use_item(g.current, item)
        self.refresh()
        self.announce(msg, snd, urgent=True)
        if g.current.human:
            self.set_actions([])
            self.later(self.pre_roll_menu)

    def cpu_pre_roll(self):
        g = self.game
        item = cpu_item_choice(g, g.current)
        if item:
            self.do_item(item)
            self.later(self.do_roll)
        else:
            self.do_roll()

    def do_roll(self):
        g = self.game
        self.set_actions([])
        self.dice = g.roll()
        total = sum(self.dice)
        self.sounds.play("dice")
        if len(self.dice) > 1:
            text = f"{g.current.name} rolls {join_and(str(d) for d in self.dice)}, total {total}."
        else:
            text = f"{g.current.name} rolls a {total}."
        self.refresh()
        self.announce(text, urgent=True)
        self.later(lambda: self.move(total), 500)

    def move(self, left):
        g = self.game
        p = g.current
        if left <= 0:
            self.after_move()
            return
        on_star = g.step(p)
        self.sounds.play("step")
        self.refresh()
        left -= 1
        if on_star:
            self.later(lambda: self.reach_star(left), 200, wait_speech=False)
        else:
            self.later(lambda: self.move(left), STEP_MS.get(self.settings["speed"], 260),
                       wait_speech=False)

    def reach_star(self, left):
        g = self.game
        p = g.current
        if p.coins < STAR_PRICE:
            self.announce(f"{p.name} reaches the star, but has only {plural(p.coins, 'coin')}. "
                          f"A star costs {STAR_PRICE}.", "nostar")
            self.later(lambda: self.move(left))
            return
        if not p.human:
            self.buy_star(left)
            return
        self.announce(f"You reached the star! Buy it for {STAR_PRICE} coins? "
                      f"You have {p.coins}. Press Y for yes or N for no.", "shop")
        self.set_actions([("_Yes, buy the star (Y)", ["y"], lambda: self.buy_star(left)),
                          ("_No thanks (N)", ["n", "escape"], lambda: self.skip_star(left))])

    def buy_star(self, left):
        g = self.game
        p = g.current
        self.set_actions([])
        g.buy_star(p)
        self.refresh()
        self.announce(f"{p.name} buys a star! {p.name} now has {plural(p.stars, 'star')}. "
                      f"The star flies away to space {g.star + 1}.", "star", urgent=True)
        self.later(lambda: self.move(left), 900)

    def skip_star(self, left):
        self.set_actions([])
        self.announce("You walk past the star.", urgent=True)
        self.later(lambda: self.move(left), 300)

    def after_move(self):
        g = self.game
        p = g.current
        msg, snd, extra = g.land(p)
        self.refresh()
        self.announce(msg, snd)
        if extra == "shop":
            self.later(self.open_shop)
        else:
            self.later(self.end_turn)

    def open_shop(self):
        g = self.game
        p = g.current
        if not p.human:
            item = cpu_shop_choice(g, p)
            if item and g.buy_item(p, item):
                self.refresh()
                self.announce(f"{p.name} buys a {item}.", "item")
            else:
                self.announce(f"{p.name} buys nothing.")
            self.later(self.end_turn)
            return
        if len(p.items) >= MAX_ITEMS:
            self.announce("Your bag is full, so you can't buy anything.")
            self.later(self.end_turn)
            return
        acts = []
        spoken = []
        for n, item in enumerate(ITEM_NAMES, 1):
            price, what = ITEMS[item]
            ok = p.coins >= price
            acts.append((f"_{n}. {item}, {price} coins: {what}" + ("" if ok else " (too expensive)"),
                         [str(n), f"kp_{n}"], lambda item=item: self.shop_buy(item)))
            spoken.append(f"{n}, {item}, {price} coins")
        acts.append(("_Leave the shop (Escape)", ["escape", "n"], self.shop_leave))
        self.sounds.play("welcome")
        self.announce(f"Welcome to the shop! You have {plural(p.coins, 'coin')}. "
                      + ". ".join(spoken) + ". Press a number to buy, or Escape to leave.")
        self.set_actions(acts)

    def shop_buy(self, item):
        g = self.game
        p = g.current
        if p.coins < ITEMS[item][0]:
            self.sounds.play("wrong")
            self.say(f"You need {ITEMS[item][0]} coins for the {item}, "
                     f"but you have {p.coins}.", urgent=True)
            return
        g.buy_item(p, item)
        self.set_actions([])
        self.refresh()
        self.announce(f"You buy a {item}. Thank you!", "item", urgent=True)
        self.later(self.end_turn)

    def shop_leave(self):
        self.set_actions([])
        self.announce("You leave the shop.", urgent=True)
        self.later(self.end_turn)

    def end_turn(self):
        if self.game.next_turn():
            self.start_minigame()
        else:
            self.begin_turn()

    # ------------------------------------------------------------------ minigames
    def build_minigame(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=20)
        self.mg_title = Gtk.Label(xalign=0)
        self.mg_title.get_style_context().add_class("heading")
        box.pack_start(self.mg_title, False, False, 0)
        self.mg_rules = Gtk.Label(xalign=0, wrap=True)
        self.mg_rules.get_style_context().add_class("big")
        box.pack_start(self.mg_rules, False, False, 0)
        self.mg_area = Gtk.DrawingArea()
        self.mg_area.set_vexpand(True)
        self.mg_area.set_can_focus(True)
        self.name_of(self.mg_area, "Minigame")
        self.mg_area.connect("draw", self.draw_minigame)
        box.pack_start(self.mg_area, True, True, 0)
        self.mg_status = Gtk.Label(xalign=0.5, wrap=True)
        self.mg_status.get_style_context().add_class("huge")
        box.pack_start(self.mg_status, False, False, 0)
        self.mg_buttons = Gtk.Box(spacing=10)
        box.pack_start(self.mg_buttons, False, False, 0)
        return box

    def mg_set_buttons(self, actions):
        self.actions = actions
        for c in self.mg_buttons.get_children():
            self.mg_buttons.remove(c)
        first = None
        for label, keys, cb in actions:
            b = self.button(label, cb)
            b.get_style_context().add_class("big")
            self.mg_buttons.pack_start(b, False, False, 0)
            first = first or b
        self.mg_buttons.show_all()
        if first:
            self.focus(first)
        else:
            self.focus(self.mg_area, silent=True)

    def start_minigame(self):
        g = self.game
        self.mg_kind = MG_BY_KEY[g.pick_minigame([m.kind for m in MINIGAMES])]
        self.mg = None
        self.mg_scores = {}
        self.mg_queue = [p for p in g.players if p.human]
        self.set_actions([])
        self.stack.set_visible_child_name("minigame")
        self.mg_title.set_text(f"Minigame: {self.mg_kind.title}")
        self.mg_rules.set_text(self.mg_kind.rules)
        self.mg_status.set_text("")
        self.mg_area.queue_draw()
        self.sounds.play("minigame")
        text = f"Minigame time! {self.mg_kind.title}. {self.mg_kind.rules}"
        self.log_add(text)
        self.last_msg = text
        self.say(text, urgent=True)
        self.mg_set_buttons([])
        self.later(self.mg_next_player, 1500)

    def mg_next_player(self):
        if not self.mg_queue:
            self.mg_results()
            return
        p = self.mg_queue[0]
        self.mg = None
        self.mg_area.queue_draw()
        more = len([q for q in self.game.players if q.human]) > 1
        who = f"{p.name}, take the keyboard. " if more else ""
        text = (f"{who}{p.name}, press Space or Enter when you are ready. "
                f"Press R to hear the rules again.")
        self.mg_status.set_text(f"{p.name}: ready?")
        self.say(text, urgent=False)
        self.mg_set_buttons([("I'm _ready (Space)", [], self.mg_begin),
                             ("Hear the _rules (R)", ["r"], self.mg_repeat_rules)])

    def mg_repeat_rules(self):
        self.say(self.mg_kind.rules, urgent=True)

    def mg_begin(self):
        if self.mg is not None or not self.mg_queue:
            return
        p = self.mg_queue[0]
        self.mg_set_buttons([])
        self.speaker.stop()
        self.mg = self.mg_kind(self, p)
        self.mg_area.queue_draw()
        self.mg.start()

    def mg_finished(self, mg, score):
        p = self.mg_queue.pop(0)
        self.mg_scores[p] = score
        self.log_add(f"{p.name} scores {mg.fmt(score)} in {mg.title}.")
        self.later(self.mg_next_player, 600)

    def mg_results(self):
        g = self.game
        kind = self.mg_kind
        self.mg = None
        scores = []
        for p in g.players:
            if p not in self.mg_scores:
                self.mg_scores[p] = cpu_score(kind.kind, p.level, g.rng)
            scores.append(self.mg_scores[p])
        results = g.award(scores, kind.low_better)
        lines = [f"{ordinal(r)}: {p.name}, {kind.fmt(self.mg_scores[p])}"
                 + (f", plus {plural(c, 'coin')}" if c else "") for p, r, c in results]
        self.sounds.play("win")
        self.sounds.play("cheer")
        self.mg_status.set_text("")
        self.mg_rules.set_text("Results\n" + "\n".join(lines))
        self.mg_area.queue_draw()
        text = f"{kind.title} results. " + ". ".join(lines) + "."
        self.log_add(text)
        self.say(text)
        self.refresh()
        if any(p.human for p in g.players):
            self.mg_set_buttons([("_Continue (Space)", [], self.after_minigame)])
        else:
            self.mg_set_buttons([])
            self.later(self.after_minigame, 1500)

    def after_minigame(self):
        if self.stack.get_visible_child_name() != "minigame":
            return
        self.mg_set_buttons([])
        self.gen += 1         # cancel anything left over from the minigame
        self.speaker.stop()
        self.stack.set_visible_child_name("game")
        if self.game.end_round():
            self.end_game()
        else:
            self.start_round()

    def draw_minigame(self, area, cr):
        w, h = area.get_allocated_width(), area.get_allocated_height()
        col = self.colors()
        cr.set_source_rgb(*col["bg"])
        cr.paint()
        if self.mg is not None:
            self.mg.draw(cr, w, h, col)

    # ------------------------------------------------------------------ the end
    def build_end(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin=24)
        self.end_title = Gtk.Label(xalign=0)
        self.end_title.get_style_context().add_class("heading")
        box.pack_start(self.end_title, False, False, 0)
        self.end_text = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self.end_text.get_style_context().add_class("big")
        box.pack_start(self.end_text, False, False, 0)
        row = Gtk.Box(spacing=12)
        self.again_button = self.button("Play _again with the same players",
                                        lambda: self.start_game(same=True))
        row.pack_start(self.again_button, False, False, 0)
        row.pack_start(self.button("_New game", self.new_game), False, False, 0)
        row.pack_start(self.button("_Quit", self.quit), False, False, 0)
        box.pack_start(row, False, False, 0)
        return box

    def end_game(self):
        g = self.game
        self.set_actions([])
        parts = ["The party is over!"]
        if g.bonus:
            parts += ["Time for the bonus stars."] + g.bonus_stars()
        st = g.standings()
        winners = [p for r, p in st if r == 1]
        lines = [f"{ordinal(r)}: {p.full_name}, {plural(p.stars, 'star')}, "
                 f"{plural(p.coins, 'coin')}" for r, p in st]
        if len(winners) == 1:
            parts.append(f"The winner is {winners[0].full_name}!")
        else:
            parts.append(f"It's a tie between {join_and(p.name for p in winners)}!")
        self.end_title.set_text(f"{join_and(p.name for p in winners)} "
                                f"{'wins' if len(winners) == 1 else 'win'}!")
        self.end_text.set_text("\n".join(parts) + "\n\nFinal standings:\n" + "\n".join(lines))
        self.stack.set_visible_child_name("end")
        self.sounds.play("win")
        self.sounds.play("cheer")
        self.say(" ".join(parts) + " Final standings. " + ". ".join(lines) + ".", urgent=True)
        self.again_button.grab_focus()

    def new_game(self):
        self.gen += 1
        self.mg = None
        self.actions = []
        self.speaker.stop()
        self.stack.set_visible_child_name("setup")
        self.start_button.grab_focus()
        self.say("New game. Choose the players, then press Start game.", urgent=True)

    # ------------------------------------------------------------------ info keys
    def space_text(self, i):
        g = self.game
        parts = [f"Space {i + 1}, {SPACE_NAMES[BOARD[i]]}"]
        if i == g.star:
            parts.append("The star is here")
        here = [p.name for p in g.players if p.pos == i]
        if here:
            parts.append(f"{join_and(here)} {'is' if len(here) == 1 else 'are'} here")
        if g.players:
            d = (i - g.current.pos) % N
            if d:
                parts.append(f"{plural(d, 'space')} ahead of {g.current.name}")
        return ". ".join(parts) + "."

    def explore(self, delta):
        g = self.game
        if self.cursor is None:
            self.cursor = g.current.pos
        self.cursor = (self.cursor + delta) % N
        self.board.queue_draw()
        self.sounds.play("blip")
        self.say(self.space_text(self.cursor), urgent=True)

    def star_info(self):
        g = self.game
        lines = [f"The star is on space {g.star + 1}."]
        for p in g.players:
            lines.append(f"{p.name} is {plural(g.dist_to_star(p.pos), 'space')} away")
        return " ".join(lines[:1]) + " " + ". ".join(lines[1:]) + "."

    def scores_info(self):
        st = self.game.standings()
        return "Scores. " + ". ".join(
            f"{ordinal(r)}: {p.name}, {plural(p.stars, 'star')}, {plural(p.coins, 'coin')}"
            for r, p in st) + "."

    def players_info(self):
        g = self.game
        return " ".join(f"{p.name} is on space {p.pos + 1}, {SPACE_SHORT[BOARD[p.pos]]}."
                        for p in g.players)

    def me_info(self):
        g = self.game
        humans = [p for p in g.players if p.human]
        p = g.current if g.current.human or not humans else humans[0]
        items = join_and(f"{i}, which lets you {ITEMS[i][1]}" for i in p.items) \
            if p.items else "no items"
        return (f"{p.name}: {plural(p.coins, 'coin')}, {plural(p.stars, 'star')}, "
                f"{plural(len(p.items), 'item')}: {items}.")

    def turn_info(self):
        g = self.game
        return (f"Round {g.round} of {g.rounds}. It is {g.current.name}'s turn."
                + (" Final Frenzy: blue and red spaces count double." if g.frenzy() else ""))

    # ------------------------------------------------------------------ keys
    def on_key(self, widget, ev):
        name = Gdk.keyval_name(ev.keyval) or ""
        low = name.lower()
        ctrl = bool(ev.state & Gdk.ModifierType.CONTROL_MASK)
        alt = bool(ev.state & Gdk.ModifierType.MOD1_MASK)
        page = self.stack.get_visible_child_name()
        if ctrl and low == "q":
            self.quit()
            return True
        if ctrl and low == "n":
            self.new_game()
            return True
        fkeys = {"F1": self.show_help, "F2": lambda: self.toggle("speech", "Voice"),
                 "F3": lambda: self.toggle("sounds", "Sound effects"),
                 "F4": lambda: self.toggle("speak_focus", "Speak focused button"),
                 "F5": lambda: self.change_rate(-25), "F6": lambda: self.change_rate(25),
                 "F7": lambda: self.toggle("large", "Large text"),
                 "F8": lambda: self.toggle("contrast", "High contrast"),
                 "F9": self.cycle_speed}
        if name in fkeys:
            fkeys[name]()
            return True
        if ctrl or alt:
            return False
        # a minigame in progress gets every key
        if page == "minigame" and self.mg is not None:
            if name == "Escape":
                self.speaker.stop()
            if self.mg.alive:
                self.mg.key(name)
            return True
        if isinstance(self.get_focus(), (Gtk.Entry, Gtk.TextView)) and page == "setup":
            return False
        for label, keys, cb in (list(self.actions) if page in ("game", "minigame") else []):
            if low in keys:
                cb()
                return True
        if page == "setup":
            return False
        if name == "Escape":
            self.speaker.stop()
            return True
        if low == "h":
            self.show_help()
            return True
        if name == "period" or name == "KP_Decimal":
            self.say(self.last_msg or self.speaker.last, urgent=True)
            return True
        if page != "game" or not self.game:
            return False
        info = {"w": self.star_info, "s": self.scores_info, "p": self.players_info,
                "m": self.me_info, "t": self.turn_info}
        if low in info:
            self.say(info[low](), urgent=True)
            return True
        moves = {"Right": 1, "Left": -1, "Page_Down": 8, "Page_Up": -8}
        if name in moves and not isinstance(self.get_focus(), Gtk.TextView):
            self.explore(moves[name])
            return True
        if name == "Home":
            self.cursor = None
            self.explore(0)
            return True
        return False

    def on_key_release(self, widget, ev):
        if self.mg is not None and self.mg.alive:
            self.mg.release(Gdk.keyval_name(ev.keyval) or "")
        return False

    def toggle(self, key, label):
        val = not self.settings[key]
        self.set_setting(key, val)
        if key == "speech" and val is False:
            self.speaker.enabled = True
            self.say(f"{label} off.", urgent=True)
            self.speaker.enabled = False
        else:
            self.say(f"{label} {'on' if val else 'off'}.", urgent=True)

    def change_rate(self, d):
        self.set_setting("rate", max(80, min(400, self.settings["rate"] + d)))
        self.say(f"Voice speed {self.settings['rate']}.", urgent=True)

    def cycle_speed(self):
        names = list(SPEEDS)
        cur = names.index(self.settings["speed"]) if self.settings["speed"] in names else 1
        new = names[(cur + 1) % len(names)]
        self.speed_combo.set_active(names.index(new))
        self.set_setting("speed", new)
        self.say(f"Game speed {new}.", urgent=True)

    def show_help(self):
        d = Gtk.Dialog(title="Dice Dash Party help", transient_for=self, modal=True)
        d.add_button("_Close", Gtk.ResponseType.CLOSE)
        d.set_default_size(820, 620)
        tv = Gtk.TextView(editable=False, wrap_mode=Gtk.WrapMode.WORD, cursor_visible=True,
                          monospace=True)
        tv.get_buffer().set_text(HELP)
        self.name_of(tv, "Help text")
        sc = Gtk.ScrolledWindow()
        sc.set_vexpand(True)
        sc.add(tv)
        d.get_content_area().pack_start(sc, True, True, 0)
        d.connect("set-focus", self.on_set_focus)
        d.show_all()
        tv.grab_focus()
        self.say("Help. Use the arrow keys to read, Escape to close.", urgent=True)
        d.run()
        d.destroy()

    def on_quit(self, *_):
        self.quit()
        return True

    def quit(self):
        self.gen += 1
        self.speaker.stop()
        save_settings(self.settings)
        Gtk.main_quit()

    # ------------------------------------------------------------------ drawing
    @staticmethod
    def cell_of(i):
        """Spaces run clockwise around the edge of a 9 by 9 grid, from the top left."""
        if i < 8:
            return 0, i
        if i < 16:
            return i - 8, 8
        if i < 24:
            return 8, 8 - (i - 16)
        return 8 - (i - 24), 0

    def draw_board(self, area, cr):
        w, h = area.get_allocated_width(), area.get_allocated_height()
        col = self.colors()
        cr.set_source_rgb(*col["bg"])
        cr.paint()
        g = self.game
        size = min(w, h) - 20
        cs = size / 9
        ox, oy = (w - size) / 2, (h - size) / 2
        # path between spaces
        cr.set_source_rgba(*col["line"], 0.5)
        cr.set_line_width(cs * 0.12)
        for i in range(N + 1):
            r, c = self.cell_of(i % N)
            x, y = ox + c * cs + cs / 2, oy + r * cs + cs / 2
            cr.line_to(x, y)
        cr.stroke()
        for i, kind in enumerate(BOARD):
            r, c = self.cell_of(i)
            x, y = ox + c * cs + cs * 0.08, oy + r * cs + cs * 0.08
            s = cs * 0.84
            cr.set_source_rgb(*SPACE_COLORS[kind])
            rounded(cr, x, y, s, s, s * 0.2)
            cr.fill()
            draw_center_text(cr, x + s / 2, y + s * 0.38, SPACE_MARKS[kind], s * 0.32,
                             (0.1, 0.1, 0.1) if kind == "S" else (1, 1, 1))
            draw_center_text(cr, x + s / 2, y + s * 0.8, str(i + 1), s * 0.18,
                             (0.1, 0.1, 0.1) if kind == "S" else (1, 1, 1))
            if g and i == g.star:
                star_shape(cr, x + s * 0.82, y + s * 0.18, s * 0.3)
                cr.set_source_rgb(1, 0.85, 0.1)
                cr.fill_preserve()
                cr.set_source_rgb(0.4, 0.3, 0)
                cr.set_line_width(2)
                cr.stroke()
            if g and self.cursor == i:
                cr.set_source_rgb(*((0, 1, 1) if self.settings["contrast"] else (0, 0, 0)))
                cr.set_line_width(5)
                rounded(cr, x - 3, y - 3, s + 6, s + 6, s * 0.2)
                cr.stroke()
        if not g:
            return
        # tokens
        for idx, p in enumerate(g.players):
            r, c = self.cell_of(p.pos)
            x = ox + c * cs + cs * (0.28 + 0.44 * (idx % 2))
            y = oy + r * cs + cs * (0.28 + 0.44 * (idx // 2))
            rad = cs * 0.17 * (1.25 if p is g.current else 1)
            cr.set_source_rgb(*p.color)
            cr.new_path()
            cr.arc(x, y, rad, 0, 2 * math.pi)
            cr.fill_preserve()
            cr.set_source_rgb(*((1, 1, 1) if p is g.current else (0.1, 0.1, 0.1)))
            cr.set_line_width(3 if p is g.current else 1.5)
            cr.stroke()
            draw_center_text(cr, x, y, p.name[:1].upper(), rad * 1.1, (0, 0, 0))
        # centre panel
        cx, cy = ox + size / 2, oy + size / 2
        draw_center_text(cr, cx, oy + cs * 1.6, "Sunny Boardwalk", cs * 0.5, col["fg"])
        draw_center_text(cr, cx, oy + cs * 2.4, f"Round {min(g.round, g.rounds)} of {g.rounds}",
                         cs * 0.4, col["fg"])
        if self.dice:
            dw = cs * 0.9
            start = cx - (len(self.dice) * dw * 1.2) / 2
            for k, d in enumerate(self.dice):
                x = start + k * dw * 1.2
                cr.set_source_rgb(1, 1, 1)
                rounded(cr, x, cy - dw / 2, dw, dw, dw * 0.2)
                cr.fill_preserve()
                cr.set_source_rgb(0, 0, 0)
                cr.set_line_width(2)
                cr.stroke()
                draw_center_text(cr, x + dw / 2, cy, str(d), dw * 0.55, (0, 0, 0))
        y = oy + cs * 5.6
        for p in sorted(g.players, key=lambda q: (-q.stars, -q.coins)):
            cr.set_source_rgb(*p.color)
            cr.new_path()
            cr.arc(ox + cs * 1.8, y, cs * 0.15, 0, 2 * math.pi)
            cr.fill()
            cr.set_source_rgb(*col["fg"])
            cr.select_font_face("Sans", 0, 1)
            cr.set_font_size(cs * 0.3)
            cr.move_to(ox + cs * 2.1, y + cs * 0.1)
            cr.show_text(f"{p.name}: {p.stars} ★  {p.coins} coins")
            y += cs * 0.45


def rounded(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def star_shape(cr, x, y, r):
    cr.new_path()
    for k in range(10):
        ang = -math.pi / 2 + k * math.pi / 5
        rad = r if k % 2 == 0 else r * 0.45
        cr.line_to(x + rad * math.cos(ang), y + rad * math.sin(ang))
    cr.close_path()


def main():
    if "--version" in sys.argv:
        print(f"{APP_NAME} {VERSION}")
        return
    GLib.set_prgname("dice-dash-party")
    GLib.set_application_name(APP_NAME)
    DiceDashParty()
    Gtk.main()


if __name__ == "__main__":
    main()
