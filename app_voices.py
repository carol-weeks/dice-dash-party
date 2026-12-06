"""Voices shared by all the apps.

Speaks with the voices in Speech Dispatcher, or with eSpeak NG when that is not running.
The chosen voice is saved in ~/.config/app-voices.json, so one choice works in every app.
This same file is copied into each project.
"""
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time

CONFIG = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "app-voices.json")
DEFAULT = "default"
CLASSIC = "espeak"
NICE = {"openevv": "OpenEVV", "rhvoice": "RHVoice"}
_active = set()


def get_voice():
    try:
        with open(CONFIG, encoding="utf-8") as f:
            return str(json.load(f)["voice"])
    except (OSError, ValueError, KeyError, TypeError):
        return DEFAULT


def set_voice(voice):
    try:
        os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
        with open(CONFIG, "w", encoding="utf-8") as f:
            json.dump({"voice": voice}, f)
    except OSError:
        pass


class _Connection:
    """A small client for Speech Dispatcher's text protocol (SSIP)."""

    def __init__(self):
        run = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        self.sock = socket.socket(socket.AF_UNIX)
        self.buf = b""
        try:
            self.sock.settimeout(2)
            self.sock.connect(os.path.join(run, "speech-dispatcher", "speechd.sock"))
            self.command("SET SELF CLIENT_NAME user:apps:main")
        except OSError:
            self.sock.close()
            raise

    def line(self):
        while b"\n" not in self.buf:
            data = self.sock.recv(4096)
            if not data:
                raise OSError("Speech Dispatcher closed the connection")
            self.buf += data
        line, self.buf = self.buf.split(b"\n", 1)
        return line.decode("utf-8", "replace").rstrip("\r")

    def reply(self):
        """Read one reply or event: (code, list of data lines)."""
        rows = []
        while True:
            line = self.line()
            if line[3:4] != "-":
                return line[:3], rows
            rows.append(line[4:])

    def command(self, text):
        self.sock.sendall(text.encode("utf-8") + b"\r\n")
        code, rows = self.reply()
        while code.startswith("7"):  # an event that came in between
            code, rows = self.reply()
        if not code.startswith("2"):
            raise OSError(f"Speech Dispatcher: {code}")
        return rows

    def close(self):
        self.sock.close()


def _chunks(text, size=600):
    """Split long text at sentence ends."""
    out, cur = [], ""
    for part in re.split(r"(?<=[.!?;:])\s+|\n+", text):
        if cur and len(cur) + len(part) > size:
            out.append(cur)
            cur = ""
        cur = (cur + " " + part).strip()
    return out + [cur] if cur else out


def _espeak(text, rate, lang):
    exe = shutil.which("espeak-ng") or shutil.which("espeak")
    if not exe:
        return None
    p = subprocess.Popen([exe, "-s", str(int(rate)), "-v", lang, "--stdin"], stdin=subprocess.PIPE,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def feed():
        try:
            p.stdin.write(text.encode("utf-8"))
            p.stdin.close()
        except OSError:
            pass
    threading.Thread(target=feed, daemon=True).start()
    return p


class Speech:
    """One spoken message. poll() and terminate() work like subprocess.Popen."""

    def __init__(self, text, rate, lang, voice):
        self.text, self.rate, self.lang, self.voice = text, rate, lang, voice
        self.stopped = False
        self.finished = threading.Event()
        self.lock = threading.Lock()
        self.conn = None
        self.proc = None
        _active.add(self)
        threading.Thread(target=self._run, daemon=True).start()

    def poll(self):
        return 0 if self.finished.is_set() else None

    def wait(self, timeout=None):
        self.finished.wait(timeout)
        return 0

    def terminate(self):
        with self.lock:
            self.stopped = True
            try:
                if self.conn:
                    self.conn.sock.sendall(b"CANCEL SELF\r\n")
                if self.proc:
                    self.proc.terminate()
            except OSError:
                pass
        self.finished.set()

    def _run(self):
        left = _chunks(self.text)
        try:
            try:
                if self.voice != CLASSIC and self.lang.startswith("en"):
                    self._dispatcher(left)
            except OSError:
                pass  # say whatever is left with eSpeak
            with self.lock:
                if left and not self.stopped:
                    self.proc = _espeak("\n".join(left), self.rate, self.lang)
            if self.proc:
                self.proc.wait()
        except OSError:
            pass
        finally:
            self.finished.set()
            _active.discard(self)

    def _dispatcher(self, left):
        conn = _Connection()
        try:
            if "/" in self.voice:
                module, voice = self.voice.split("/", 1)
                conn.command(f"SET SELF OUTPUT_MODULE {module}")
                conn.command(f"SET SELF SYNTHESIS_VOICE {voice}")
            # 175 words a minute is the apps' normal speed: use the speed set for the computer's voice.
            rows = conn.command("GET RATE")
            base = int(rows[0]) if rows and rows[0].lstrip("-").isdigit() else 0
            rate = max(-100, min(100, int(base + (self.rate - 175) * 0.5)))
            conn.command(f"SET SELF RATE {rate}")
            conn.command("SET SELF PRIORITY MESSAGE")
            conn.command("SET SELF NOTIFICATION END ON")
            conn.command("SET SELF NOTIFICATION CANCEL ON")
            while left:
                with self.lock:
                    if self.stopped:
                        return
                    conn.command("SPEAK")
                    body = left[0].replace("\r", " ").replace("\n", " ")
                    if body.startswith("."):
                        body = "." + body
                    rows = conn.command(body + "\r\n.")
                    msg = rows[0] if rows else ""
                    self.conn = conn
                if not self._wait_end(conn, msg, 20 + len(body) / 4):
                    return
                left.pop(0)
        finally:
            with self.lock:
                self.conn = None
            conn.close()

    def _wait_end(self, conn, msg, seconds):
        """True when the message was spoken, False when it was stopped."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.stopped:
                return False
            conn.sock.settimeout(0.5)
            try:
                code, rows = conn.reply()
            except socket.timeout:
                continue
            finally:
                conn.sock.settimeout(2)
            if rows and rows[0] == msg and code in ("702", "703"):
                return code == "702" or not self.stopped
        return True


def start(text, rate=175, lang="en-us", voice=None):
    """Start speaking. Returns a Speech object."""
    return Speech(str(text), rate, lang, voice or get_voice())


def stop_all():
    for s in list(_active):
        s.terminate()


def voices():
    """[(id, name to show)] of the English voices on this computer."""
    out = []
    try:
        conn = _Connection()
        try:
            out.append((DEFAULT, "Computer's normal voice"))
            for module in conn.command("LIST OUTPUT_MODULES"):
                if module.startswith(("espeak", "dummy")):
                    continue
                try:
                    conn.command(f"SET SELF OUTPUT_MODULE {module}")
                    for row in conn.command("LIST SYNTHESIS_VOICES"):
                        bits = row.split("\t")
                        if len(bits) > 1 and bits[1].lower().startswith("en"):
                            nice = bits[0].replace("enus-", "").replace("-", " ").capitalize()
                            nice = re.sub(r"(\d+)$", r" \1", nice)
                            out.append((f"{module}/{bits[0]}", f"{nice}, {NICE.get(module, module)}"))
                except socket.timeout:
                    raise
                except OSError:
                    continue
        finally:
            conn.close()
    except OSError:
        pass
    if shutil.which("espeak-ng") or shutil.which("espeak") or not out:
        out.append((CLASSIC, "Classic eSpeak"))
    return out


def voice_row(label="Voice for a_ll my apps:", before=None, get_rate=None):
    """A labelled GTK list of voices. Choosing one saves it and speaks a sample."""
    from gi.repository import Gtk
    row = Gtk.Box(spacing=8)
    combo = Gtk.ComboBoxText()
    for key, text in voices():
        combo.append(key, text)
    if not combo.set_active_id(get_voice()):
        combo.set_active(0)
    acc = combo.get_accessible()
    if acc:
        acc.set_name("Voice for all my apps")

    def changed(c):
        set_voice(c.get_active_id())
        if before:
            before()
        stop_all()
        start("Hello, this is my voice.", get_rate() if get_rate else 175)
    combo.connect("changed", changed)
    lab = Gtk.Label(label=label, use_underline=True, xalign=0)
    lab.set_mnemonic_widget(combo)
    row.pack_start(lab, False, False, 0)
    row.pack_start(combo, False, False, 0)
    return row
