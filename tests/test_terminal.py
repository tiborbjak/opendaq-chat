"""Runs a peer in a real terminal, next to one that uses pipes."""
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


class TerminalPeer:
    def __init__(self, test, name, port, rows=24):
        logs = tempfile.TemporaryDirectory()
        test.addCleanup(logs.cleanup)
        env = {**os.environ, "OPENDAQ_CHAT_ROOM": ROOM, "TMPDIR": logs.name, "TERM": "xterm", "PROMPT_TOOLKIT_NO_CPR": "1"}
        self._master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, 80, 0, 0))
        # The controlling terminal is what turns a typed Ctrl+C into a signal.
        self._process = subprocess.Popen(
            [sys.executable, "-m", "opendaq_chat", "--name", name, "--port", str(port)], env=env, stdin=slave,
            stdout=slave, stderr=slave, start_new_session=True, preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))
        os.close(slave)
        self.output = ""
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        test.addCleanup(self._clean_up)

    def _read(self):
        try:
            while data := os.read(self._master, 65536):
                self.output += data.decode(errors="replace")
        except OSError:  # Linux reports the closed terminal this way
            pass

    def _clean_up(self):
        self._process.kill()
        self._process.wait()
        self._reader.join(TIMEOUT)
        os.close(self._master)

    def type(self, text):
        os.write(self._master, text.encode())

    def expect(self, pattern):
        deadline = time.monotonic() + TIMEOUT
        while not re.search(pattern, self.output):
            if time.monotonic() > deadline:
                raise AssertionError(f"no {pattern!r} in {self.output!r}")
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

    def test_a_line_divides_earlier_messages_from_new_ones(self):
        bob = Peer(self, "bob", PORT + 1)
        bob.send("early")
        bob.expect(r"\* nobody has joined yet.*")
        ana = TerminalPeer(self, "ana", PORT)
        ana.expect(r"\[\d\d:\d\d\] \x1b\[\d+mbob\x1b\[0m: early\r?\n[^\n]*──── earlier messages above ────")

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
                ana.expect("nice :muscl.*Tab picks, Enter")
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
        ana.expect(r'\a\x1b\[2m\* bob reacted 👍 to ana: "mine"')
        self.assertEqual(ana.output.count("\a"), 2)

    def test_ctrl_c(self):
        for delay in (0.3, 0.6, 1, 2):
            with self.subTest(delay=delay):
                peer = TerminalPeer(self, "ana", PORT)
                time.sleep(delay)
                peer.type("\x03")
                self.assertEqual(peer.exit_code(), 0, peer.output)
                self.assertNotIn("Traceback", peer.output)
