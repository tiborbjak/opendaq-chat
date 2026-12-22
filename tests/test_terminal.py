"""Runs a peer in a real terminal, next to one that uses pipes."""
import codecs
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest

if sys.platform == "win32":
    raise unittest.SkipTest("needs a Unix terminal")

import fcntl
import pty
import termios

from opendaq_chat.ui import BELL_INTERVAL
from test_app import PORT, ROOM, TIMEOUT, Peer


COLUMNS = 80


class Display:
    """What a terminal shows after the output that the prompt is known to send."""

    def __init__(self, rows):
        self.rows = [[" "] * COLUMNS for _ in range(rows)]
        self.y = self.x = 0

    def feed(self, text):
        for sequence, count, kind, char in re.findall(r"(\x1b\[\??(\d*)[\d;]*([A-Za-z]))|(.)", text, re.DOTALL):
            count = int(count or 1)
            if kind == "J":
                self.rows[self.y][self.x:] = [" "] * (COLUMNS - self.x)
                self.rows[self.y + 1:] = [[" "] * COLUMNS for _ in self.rows[self.y + 1:]]
            elif kind == "K":
                self.rows[self.y][self.x:] = [" "] * (COLUMNS - self.x)
            elif kind in ("A", "B"):
                self.y = min(max(self.y + (count if kind == "B" else -count), 0), len(self.rows) - 1)
            elif kind == "C" or kind == "D" or char == "\b":
                self.x = min(max(self.x + (count if kind == "C" else -count), 0), COLUMNS - 1)
            elif char == "\r":
                self.x = 0
            elif char == "\n":
                self._down()
            elif char:
                if self.x == COLUMNS:
                    self._down()
                    self.x = 0
                self.rows[self.y][self.x] = char
                self.x += 1

    def _down(self):
        if self.y == len(self.rows) - 1:
            self.rows = [*self.rows[1:], [" "] * COLUMNS]
        else:
            self.y += 1

    def __str__(self):
        return "\n".join("".join(row).rstrip() for row in self.rows)


class TerminalPeer:
    def __init__(self, test, name, port, rows=24, cwd=None, command=None, **env):
        logs = tempfile.TemporaryDirectory()
        test.addCleanup(logs.cleanup)
        env = {**os.environ, "OPENDAQ_CHAT_ROOM": ROOM, "TMPDIR": logs.name, "TERM": "xterm", **env}
        self._master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, COLUMNS, 0, 0))
        # The controlling terminal is what turns a typed Ctrl+C into a signal.
        command = command or [sys.executable, "-m", "opendaq_chat", "--name", name, "--port", str(port)]
        self._process = subprocess.Popen(
            command, env=env, cwd=cwd,
            stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
            preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))
        os.close(slave)
        self.output = ""
        self._display, self._shown = Display(rows), ""
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        test.addCleanup(self._clean_up)

    def _read(self):
        try:
            while data := os.read(self._master, 65536):
                text = self._decoder.decode(data)
                self.output += text
                self._display.feed(text)
                self._shown = str(self._display)
                if "\x1b[6n" in text:  # the prompt draws at the bottom only once it knows where the cursor is
                    os.write(self._master, f"\x1b[{self._display.y + 1};1R".encode())
        except OSError:  # Linux reports the closed terminal this way
            pass

    def _clean_up(self):
        self._process.kill()
        self._process.wait()
        self._reader.join(TIMEOUT)
        os.close(self._master)

    def type(self, text):
        os.write(self._master, text.encode())

    def screen(self):
        return self._shown

    def expect(self, pattern):
        self._wait(pattern, lambda: self.output)

    def expect_screen(self, pattern):
        self._wait(pattern, self.screen)

    def _wait(self, pattern, get):
        deadline = time.monotonic() + TIMEOUT
        while not re.search(pattern, get()):
            if time.monotonic() > deadline:
                raise AssertionError(f"no {pattern!r} in {get()!r}")
            time.sleep(0.02)

    def exit_code(self):
        return self._process.wait(TIMEOUT)


class TerminalTest(unittest.TestCase):
    def test_incoming_message_keeps_the_typed_line(self):
        ana, bob = TerminalPeer(self, "ana", PORT), Peer(self, "bob", PORT + 1)
        ana.expect("bob joined")
        bob.expect(r"\* ana joined")
        ana.type("half ty")
        ana.expect("half ty")
        bob.send("sorry to interrupt")
        ana.expect("sorry to interrupt[^>]*> half ty")
        ana.type("ped\r")
        bob.expect(r"\[\d\d:\d\d\] ana: half typed")
        ana.expect(r"\[\d\d:\d\d\] \x1b\[\d+mana\x1b\[0m: half typed")
        ana.type("\x04")
        self.assertEqual(ana.exit_code(), 0, ana.output)
        bob.expect(r"\* ana left")

    def test_plot(self):
        bob = Peer(self, "bob", PORT + 1)
        ana = TerminalPeer(self, "ana", PORT)
        bob.expect(r"\* ana joined")
        ana.type("/plot bob\r")
        ana.expect("bob isn't sharing a signal")
        bob.send("/share")
        ana.expect("bob is sharing AI0, type /plot bob to see it")
        plot = r"bob's AI0 +[▁▂▃▄▅▆▇█]{%d,}  +-?\d\.\d\d V"
        for _ in range(2):
            ana.type("/plot bob\r")
            ana.expect_screen(rf"\n> *\n+{plot % 3}")
        ana.type("half ty")
        ana.expect_screen(rf"\n> half ty\n+{plot % 10}")
        bob.send("sorry to interrupt")
        ana.expect_screen(rf"\[\d\d:\d\d\] bob: sorry to interrupt\n> half ty\n+{plot % 10}")
        seen = set()
        for _ in range(20):
            seen.add(ana.screen().rpartition("\n> half ty\n")[2])
            time.sleep(0.1)
        self.assertGreater(len(seen), 8, seen)
        ana.type("ped\r")
        bob.expect(r"\[\d\d:\d\d\] ana: half typed")
        ana.expect_screen(rf"ana: half typed\n> *\n+{plot % 20}")

        ana.type("/plot off\r")
        ana.expect_screen(r"ana: half typed\n>\n*$")
        ana.type("/plot bob\r")
        ana.expect_screen(plot % 3)
        bob.send("/share off")
        ana.expect_screen(r"\* bob stopped sharing AI0\n(.*\n)*>\n*$")
        ana.expect("the plot of bob's signal has ended")
        bob.send("/share")
        ana.expect_screen(r"stopped sharing AI0\n(.*\n)*\* bob is sharing AI0")
        ana.type("/plot bob\r")
        ana.expect_screen(plot % 3)
        bob.send("/quit")
        ana.expect_screen(r"(?s)has ended.*has ended.*\n>\n*$")
        ana.expect_screen("bob left")

    def test_emoji_list_and_plot_fit_in_a_short_terminal(self):
        ana = TerminalPeer(self, "ana", PORT, rows=5)
        ana.type("/share\r")
        ana.expect("sharing a simulated signal")
        ana.type("/plot ana\r")
        ana.expect_screen("ana's AI0 +[▁▂▃▄▅▆▇█]{3}")
        ana.type("go :bic")
        ana.expect_screen(r"> go :bic.*\n.* bicycle.*\n(.*\n)*ana's AI0")

    def test_quit_while_sharing_and_plotting_myself(self):
        ana = TerminalPeer(self, "ana", PORT)
        ana.type("/share\r")
        ana.expect("sharing a simulated signal")
        ana.type("/plot ana\r")
        ana.expect_screen("ana's AI0 +[▁▂▃▄▅▆▇█]{3}")
        ana.type("/quit\r")
        self.assertEqual(ana.exit_code(), 0, ana.output)
        self.assertNotIn("Traceback", ana.output)

    def test_a_line_divides_earlier_messages_from_new_ones(self):
        bob = Peer(self, "bob", PORT + 1)
        bob.send("early")
        bob.expect(r"\* nobody has joined yet.*")
        ana = TerminalPeer(self, "ana", PORT)
        ana.expect(r"\[\d\d:\d\d\] \x1b\[\d+mbob\x1b\[0m: early\r*\n[^\n]*──── earlier messages above ────")

    def test_completes_emoji(self):
        ana, bob = TerminalPeer(self, "ana", PORT), Peer(self, "bob", PORT + 1)
        ana.expect("bob joined")
        bob.expect(r"\* ana joined")
        down, escape = "\x1b[B", "\x1b"
        ana.type("go :bic")
        ana.expect("flexed_biceps")
        ana.type(down * 3 + "\r now\r")
        bob.expect(r"\[\d\d:\d\d\] ana: go 💪 now")
        ana.type(":muscl")
        ana.expect("💪 muscle")
        ana.type("\t!\r")
        bob.expect(r"\[\d\d:\d\d\] ana: 💪!")
        bob.send("morning")
        ana.expect("morning")
        ana.type("/react :partyi")
        ana.expect("🥳 partying_face")
        ana.type("\t\r")
        bob.expect(r'\* ana reacted 🥳 to bob: "morning"  🥳 1')
        ana.type("not :fir")
        ana.expect("🔥 fire")
        ana.type(escape)
        time.sleep(1)
        ana.type("\r")
        bob.expect(r"\[\d\d:\d\d\] ana: not :fir")
        self.assertEqual(sum("ana: " in line for line in bob.lines), 3, bob.lines)

    def test_list_fits_a_short_terminal(self):
        for port, rows in enumerate((10, 4, 2, 1), PORT):
            with self.subTest(rows=rows):
                ana = TerminalPeer(self, "ana", port, rows)
                ana.expect("commands:")
                ana.type("nice :muscl")
                ana.expect("(?s)nice :muscl.*Tab picks, Enter")
                if rows > 2:
                    ana.expect("💪 muscle")
                ana.type("\t!\r")
                ana.expect(r"\[\d\d:\d\d\] \x1b\[\d+mana\x1b\[0m: nice 💪!")
                self.assertNotIn("too small", ana.output)
                ana.type("\x04")
                self.assertEqual(ana.exit_code(), 0, ana.output)

    def test_lines_with_colons_need_one_enter(self):
        ana, bob = TerminalPeer(self, "ana", PORT), Peer(self, "bob", PORT + 1)
        ana.expect("bob joined")
        bob.expect(r"\* ana joined")
        for line in ("at 14:30", "see http://example.com:80/a", "fine :)", "so: :D", ":xyzzy"):
            for key in line:
                ana.type(key)
                time.sleep(0.02)
            ana.type("\r")
            bob.expect(r"\[\d\d:\d\d\] ana: " + re.escape(line))
        for line, keys in (("yes :no", ""), (":ls", ""), ("sizes :small, :big", ""), ("above the first :lol", "\x1b[A")):
            ana.output = ""
            ana.type(line)
            ana.expect("Tab picks, Enter")
            ana.type(keys + "\r")
            bob.expect(r"\[\d\d:\d\d\] ana: " + re.escape(line))

    def test_received_messages_and_reactions_ring(self):
        ana, bob = TerminalPeer(self, "ana", PORT), Peer(self, "bob", PORT + 1)
        ana.expect("bob joined")
        bob.expect(r"\* ana joined")
        ana.type("mine\r")
        bob.expect(r"\[\d\d:\d\d\] ana: mine")
        self.assertNotIn("\a", ana.output)
        bob.send("hi")
        ana.expect(r"\a\[\d\d:\d\d\] \x1b\[\d+mbob\x1b\[0m: hi")
        time.sleep(BELL_INTERVAL)
        bob.send("/react 👍")
        ana.expect(r"\a\[\d\d:\d\d\] \x1b\[\d+mana\x1b\[0m: mine  👍 1")
        self.assertEqual(ana.output.count("\a"), 2)

    def test_ctrl_c(self):
        for delay in (0.3, 0.6, 1, 2):
            with self.subTest(delay=delay):
                peer = TerminalPeer(self, "ana", PORT)
                time.sleep(delay)
                peer.type("\x03")
                self.assertEqual(peer.exit_code(), 0, peer.output)
                self.assertNotIn("Traceback", peer.output)
