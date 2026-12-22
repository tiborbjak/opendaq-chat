"""Runs real peers as processes. They share a random room, so they stay apart from others on the network."""
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

ROOM = f"test-{uuid.uuid4().hex}"
WINDOWS = sys.platform == "win32"
PORTS_ARE_SHARED = "on Windows, openDAQ can serve on a port that is already taken"
TIMEOUT = 20
PORT = int(os.environ.get("OPENDAQ_CHAT_TEST_PORT", 7430))


class Process:
    def __init__(self, test, *args, room=ROOM):
        logs = tempfile.TemporaryDirectory()
        test.addCleanup(logs.cleanup)
        env = {**os.environ, "OPENDAQ_CHAT_ROOM": room, "TMPDIR": logs.name, "PYTHONUTF8": "1"}
        self._process = subprocess.Popen([sys.executable, *args], env=env, encoding="utf-8", stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self._changed = threading.Condition()
        self.lines = []
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        test.addCleanup(self._clean_up)

    def _read(self):
        for line in self._process.stdout:
            with self._changed:
                self.lines.append(line.rstrip("\n"))
                self._changed.notify_all()

    def kill(self):
        self._process.kill()
        self._process.wait()

    def _clean_up(self):
        self.kill()
        self._reader.join(TIMEOUT)
        self._process.stdin.close()
        self._process.stdout.close()

    def send(self, line):
        self._process.stdin.write(line + "\n")
        self._process.stdin.flush()

    def expect(self, pattern, count=1):
        """Waits until this many lines have matched the whole pattern since the start."""
        def matched():
            return sum(bool(re.fullmatch(pattern, line)) for line in self.lines) >= count

        with self._changed:
            if not self._changed.wait_for(matched, TIMEOUT):
                raise AssertionError(f"no {pattern!r} (x{count}) in:\n" + "\n".join(self.lines))

    def interrupt(self):
        # Python misses a signal that arrives just before it blocks on reading stdin.
        time.sleep(1)
        self._process.send_signal(signal.SIGINT)

    def end_input(self):
        self._process.stdin.close()

    def exit_code(self):
        code = self._process.wait(TIMEOUT)
        self._reader.join(TIMEOUT)
        return code


class Peer(Process):
    def __init__(self, test, name, port, *args, **kwargs):
        port_args = ("--port", str(port)) if port else ()
        super().__init__(test, "-m", "opendaq_chat", "--name", name, *port_args, *args, **kwargs)


class AppTest(unittest.TestCase):
    def quit(self, *peers):
        for peer in peers:
            peer.send("/quit")
        for peer in peers:
            self.assertEqual(peer.exit_code(), 0, peer.lines)

    def test_three_peers_exchange_messages(self):
        names = ["ana", "bob", "cyn"]
        peers = {name: Peer(self, name, PORT + i) for i, name in enumerate(names)}
        for name, peer in peers.items():
            for other in names:
                if other != name:
                    peer.expect(rf"\* {other} joined")
        for name, peer in peers.items():
            peer.send(f"hello from {name} žluť 🎉")
        for name, peer in peers.items():
            for other in names:
                if other != name:
                    peer.expect(rf"\[\d\d:\d\d\] {other}: hello from {other} žluť 🎉")
            self.assertEqual(sum("hello" in line for line in peer.lines), 2, peer.lines)
        peers["ana"].send("/who")
        peers["ana"].expect(r"\* here: ana \(you\), bob, cyn")
        self.quit(*peers.values())

    def test_peer_leaves_and_rejoins(self):
        ana, bob = Peer(self, "ana", PORT), Peer(self, "bob", PORT + 1)
        ana.expect(r"\* bob joined")
        bob.expect(r"\* ana joined")
        self.quit(bob)
        ana.expect(r"\* bob left")

        bob = Peer(self, "bob", PORT + 1)
        ana.expect(r"\* bob joined", count=2)
        bob.expect(r"\* ana joined")
        bob.send("back again")
        ana.expect(r"\[\d\d:\d\d\] bob: back again")
        ana.send("welcome back")
        bob.expect(r"\[\d\d:\d\d\] ana: welcome back")
        self.quit(ana, bob)

    def test_connect_without_discovery(self):
        ana = Peer(self, "ana", PORT, "--no-discovery")
        bob = Peer(self, "bob", PORT + 1, "--no-discovery")
        stranger = Peer(self, "stranger", PORT + 2, "--no-discovery", room=f"{ROOM}-other")
        for peer in (ana, bob, stranger):
            peer.expect(r"\* commands: .*")

        ana.send(f"/connect 127.0.0.1:{PORT + 1}")
        ana.expect(r"\* bob joined")
        bob.send("hi ana")
        ana.expect(r"\[\d\d:\d\d\] bob: hi ana")
        ana.send(f"/connect localhost:{PORT + 1}")
        ana.expect(rf"\* localhost:{PORT + 1}: already connected")
        ana.send(f"/connect 127.0.0.1:{PORT}")
        ana.expect(rf"\* 127.0.0.1:{PORT}: that's you")
        ana.send(f"/connect 127.0.0.1:{PORT + 2}")
        ana.expect(rf"\* 127.0.0.1:{PORT + 2}: not a chat peer")
        ana.send(f"/connect 127.0.0.1:{PORT + 4}")
        ana.expect(rf"\* could not connect to 127.0.0.1:{PORT + 4}")
        self.assertFalse([line for line in bob.lines if "joined" in line])
        self.quit(ana, bob, stranger)

    def test_malformed_data_is_not_shown(self):
        ana = Peer(self, "ana", PORT, "--no-discovery")
        rogue = Process(self, str(Path(__file__).with_name("rogue.py")), str(PORT + 1))
        rogue.expect("ready")
        ana.send(f"/connect 127.0.0.1:{PORT + 1}")
        ana.expect(r"\* mal\ufffd\[31m lory joined")
        for data in (b"\xff\x00junk", b"{}", b'{"time": 0, "text": "\\u001b[2Jdone"}'):
            rogue.send(data.hex())
        ana.expect(r"\[\d\d:\d\d\] mal\ufffd\[31m lory: \ufffd\[2Jdone")
        self.assertEqual(sum("lory:" in line for line in ana.lines), 1, ana.lines)
        self.quit(ana)

    def test_exits_cleanly(self):
        stops = [lambda peer: peer.send("/quit"), Peer.end_input]
        if not WINDOWS:  # it can't send Ctrl+C to a single process
            stops.append(Peer.interrupt)
        for port, stop in enumerate(stops, PORT):
            with self.subTest(port=port):
                peer = Peer(self, "ana", port)
                peer.expect(r"\* commands: .*")
                stop(peer)
                self.assertEqual(peer.exit_code(), 0, peer.lines)
                self.assertEqual(len(peer.lines), 2, peer.lines)

    def test_killed_peer_leaves(self):
        ana, bob = Peer(self, "ana", PORT), Peer(self, "bob", PORT + 1)
        ana.expect(r"\* bob joined")
        bob.kill()
        ana.expect(r"\* bob left")
        self.quit(ana)

    @unittest.skipIf(WINDOWS, PORTS_ARE_SHARED)
    def test_default_ports_differ(self):
        peers = [Peer(self, "ana", None, "--no-discovery") for _ in range(2)]
        for peer in peers:
            peer.expect(r"\* commands: .*")
        ports = {re.search(r"on port (\d+)", peer.lines[0])[1] for peer in peers}
        self.assertEqual(len(ports), 2, ports)
        self.quit(*peers)

    @unittest.skipIf(WINDOWS, PORTS_ARE_SHARED)
    def test_taken_port(self):
        with socket.create_server(("::", PORT), family=socket.AF_INET6, dualstack_ipv6=True):
            peer = Peer(self, "ana", PORT)
            peer.expect(f"opendaq-chat: can't serve on port {PORT}: .*")
            self.assertEqual(peer.exit_code(), 1)


if __name__ == "__main__":
    unittest.main()
