"""Runs real peers as processes. They share a random room, so they stay apart from others on the network."""
import json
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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from opendaq_chat.core.messages import MAX_MESSAGE_BYTES

ROOM = f"test-{uuid.uuid4().hex}"
WINDOWS = sys.platform == "win32"
PORTS_ARE_SHARED = "on Windows, openDAQ can serve on a port that is already taken"
TIMEOUT = 20
PORT = int(os.environ.get("OPENDAQ_CHAT_TEST_PORT", 7430))


class Process:
    def __init__(self, test, *args, room=ROOM, cwd=None, **env):
        logs = tempfile.TemporaryDirectory()
        test.addCleanup(logs.cleanup)
        env = {**os.environ, "OPENDAQ_CHAT_ROOM": room, "TMPDIR": logs.name, "PYTHONUTF8": "1", **env}
        self._process = subprocess.Popen([sys.executable, *args], env=env, cwd=cwd, encoding="utf-8",
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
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

    def unblock(self):
        """Lets others connect to the app in blocked_peer.py."""
        self._process.send_signal(signal.SIGUSR1)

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


class Viewer(Process):
    def __init__(self, test, port, **kwargs):
        super().__init__(test, str(Path(__file__).with_name("viewer.py")), str(port), **kwargs)


def old_peer(test, name, port, *args):
    return Process(test, str(Path(__file__).with_name("old_peer.py")), "--name", name, "--port", str(port), *args)


def blocked_peer(test, name, port, *args):
    return Process(test, str(Path(__file__).with_name("blocked_peer.py")), "--name", name, "--port", str(port), *args)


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
        peers["ana"].send("done :tada: at 14:30 :nosuchthing:")
        peers["bob"].expect(r"\[\d\d:\d\d\] ana: done 🎉 at 14:30 :nosuchthing:")
        peers["ana"].send("/who")
        peers["ana"].expect(r"\* here: ana \(you\), bob, cyn")
        self.quit(*peers.values())

    def test_message_sent_right_after_joined_arrives(self):
        for names in (("ana", "bob"), ("bob", "ana")):
            with self.subTest(first=names[0]):
                first = Peer(self, names[0], PORT)
                first.expect(r"\* commands: .*")
                time.sleep(1)
                peers = [first, Peer(self, names[1], PORT + 1)]

                def greet(peer, other):
                    peer.expect(rf"\* {other} joined")
                    peer.send(f"first words to {other}")

                with ThreadPoolExecutor() as pool:
                    list(pool.map(greet, peers, reversed(names)))
                for peer, name, other in zip(peers, names, reversed(names)):
                    peer.expect(rf"\[\d\d:\d\d\] {other}: first words to {name}")
                self.quit(*peers)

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

    def test_late_joiner_sees_what_was_said(self):
        ana, bob, cyn = (Peer(self, name, PORT + i) for i, name in enumerate(["ana", "bob", "cyn"]))
        for peer in (ana, bob, cyn):
            peer.expect(r"\* \w+ joined", count=2)
        said = [f"{name}: {text}" for name, text in (("cyn", "one"), ("ana", "two"), ("cyn", "three"), ("bob", "four"))]
        for peer, line in zip((cyn, ana, cyn, bob), said):
            peer.send(line.partition(": ")[2])
            for other in {ana, bob, cyn} - {peer}:
                other.expect(rf"\[\d\d:\d\d\] {line}")
        self.quit(cyn)
        ana.expect(r"\* cyn left")
        bob.expect(r"\* cyn left")

        dee = Peer(self, "dee", PORT + 3)
        dee.expect(r"\* \w+ joined", count=2)
        ana.expect(r"\* dee joined")
        ana.send("five")
        dee.expect(r"\[\d\d:\d\d\] ana: five")
        self.quit(ana)
        dee.expect(r"\* ana left")

        ana = Peer(self, "ana", PORT)
        ana.expect(r"\* \w+ joined", count=2)
        ana.expect(r"\[\d\d:\d\d\] ana: five")
        for peer in (ana, dee):
            self.assertEqual([line[8:] for line in peer.lines if line.startswith("[")], [*said, "ana: five"])

        commands = (("/history 2", ["bob: four", "ana: five"]), ("/history", [*said, "ana: five"]))
        for count, (command, expected) in enumerate(commands, 1):
            before = len(bob.lines)
            bob.send(command)
            bob.send("/who")
            bob.expect(r"\* here: .*", count=count)
            self.assertEqual([line[8:] for line in bob.lines[before:-2]], expected)
        self.assertIn("earlier messages above", bob.lines[-2])
        self.quit(ana, bob, dee)

    def test_peer_without_history_joins(self):
        old = old_peer(self, "old", PORT)
        old.expect(r"\* commands: .*")
        old.send("said before ana came")
        old.expect(r"\* nobody has joined yet.*")
        ana = Peer(self, "ana", PORT + 1)
        ana.expect(r"\* old joined")
        old.expect(r"\* ana joined")
        for peer, name, other in ((ana, "ana", old), (old, "old", ana)):
            peer.send("hi")
            other.expect(rf"\[\d\d:\d\d\] {name}: hi")
        self.assertFalse([line for line in ana.lines if "said before" in line], ana.lines)
        self.quit(ana, old)

    def test_connect_without_discovery(self):
        ana = Peer(self, "ana", PORT, "--no-discovery")
        bob = old_peer(self, "bob", PORT + 1, "--no-discovery")
        stranger = Peer(self, "stranger", PORT + 2, "--no-discovery", room=f"{ROOM}-other")
        for peer in (ana, bob, stranger):
            peer.expect(r"\* commands: .*")

        ana.send(f"/connect 127.0.0.1:{PORT + 1}")
        ana.expect(r"\* connected to bob, who can't hear you until they connect to you")
        ana.send("/who")
        ana.expect(r"\* here: ana \(you\), bob \(can't hear you\)")
        ana.send("hi bob")
        ana.expect(r"\* nobody has joined yet, so this may not have reached anyone")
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
        for peer in (ana, bob):
            self.assertFalse([line for line in peer.lines if line.endswith(" joined")], peer.lines)

        bob.send(f"/connect 127.0.0.1:{PORT}")
        for peer, other in ((ana, "bob"), (bob, "ana")):
            peer.expect(rf"\* {other} joined")
            peer.send(f"now {other} hears me")
        ana.expect(r"\[\d\d:\d\d\] bob: now ana hears me")
        bob.expect(r"\[\d\d:\d\d\] ana: now bob hears me")
        self.assertFalse([line for line in bob.lines if "can't hear" in line], bob.lines)
        self.quit(ana, bob, stranger)

    def test_connecting_from_one_side_is_enough(self):
        ana, bob = (Peer(self, name, PORT + i, "--no-discovery") for i, name in enumerate(["ana", "bob"]))
        for peer in (ana, bob):
            peer.expect(r"\* commands: .*")
        bob.send(f"/connect 127.0.0.1:{PORT}")
        for peer, other in ((ana, "bob"), (bob, "ana")):
            peer.expect(rf"\* {other} joined")
        self.quit(ana)
        bob.expect(r"\* ana left")
        self.quit(bob)

    @unittest.skipIf(WINDOWS, "the test can't block a port there")
    def test_blocked_peer_joins_and_chats(self):
        for blocked_first in (True, False):
            with self.subTest(blocked_first=blocked_first):
                peers = {}
                for name in ("bob", "ana") if blocked_first else ("ana", "bob"):
                    peers[name] = (blocked_peer(self, name, PORT + 1) if name == "bob" else Peer(self, name, PORT))
                    peers[name].expect(r"\* commands: .*")
                    peers[name].send(f"early {name}")
                ana, bob = peers["ana"], peers["bob"]
                for peer, other in ((ana, "bob"), (bob, "ana")):
                    peer.expect(rf"\* {other} joined")
                    peer.expect(rf"\[\d\d:\d\d\] {other}: early {other}")
                    peer.send("/who")
                    peer.expect(rf"\* here: \w+ \(you\), {other}")
                viewer = Viewer(self, PORT)
                viewer.expect("Who: ana, bob")
                viewer.kill()
                ana.send("hi bob")
                bob.expect(r"\[\d\d:\d\d\] ana: hi bob")
                bob.send("hi ana žluť")
                ana.expect(r"\[\d\d:\d\d\] bob: hi ana žluť")
                ana.send("/react 🎉")
                bob.expect(r'\* ana reacted 🎉 to bob: "hi ana žluť"  🎉 1')
                bob.send("/react 👍")
                ana.expect(r'\* bob reacted 👍 to ana: "hi bob"  👍 1')
                bob.send("/react 👍")
                ana.expect(r'\* bob took back 👍 from ana: "hi bob"')
                self.quit(bob)
                ana.expect(r"\* bob left")
                self.assertFalse([line for line in ana.lines if "found a peer" in line], ana.lines)
                self.quit(ana)

    @unittest.skipIf(WINDOWS, "the test can't block a port there")
    def test_no_message_is_lost_or_doubled_once_a_blocked_peer_can_be_reached(self):
        ana, bob = Peer(self, "ana", PORT), blocked_peer(self, "bob", PORT + 1)
        for peer, other in ((ana, "bob"), (bob, "ana")):
            peer.expect(rf"\* {other} joined")
        bob.unblock()
        # Longer than ana waits before the next attempt to connect.
        for i in range(400):
            bob.send(f"n{i}")
            time.sleep(0.1)
        ana.expect(r"\[\d\d:\d\d\] bob: n399")
        self.assertEqual([line.rpartition(" ")[2] for line in ana.lines if "bob: n" in line],
                         [f"n{i}" for i in range(400)])
        bob.send("/share")
        # Seen only with a connection.
        ana.expect(r"\* bob is sharing .*")
        self.assertEqual(sum(line.endswith((" joined", " left")) for line in ana.lines + bob.lines), 2)
        self.quit(bob)
        ana.expect(r"\* bob left")
        self.quit(ana)

    @unittest.skipIf(WINDOWS, "the test can't block a port there")
    def test_killed_blocked_peer_leaves(self):
        ana, bob = Peer(self, "ana", PORT), blocked_peer(self, "bob", PORT + 1)
        ana.expect(r"\* bob joined")
        bob.kill()
        time.sleep(5)
        ana.expect(r"\* bob left")
        self.quit(ana)

    @unittest.skipIf(WINDOWS, "the test can't block a port there")
    def test_blocked_peer_that_finds_nobody(self):
        ana, bob = Peer(self, "ana", PORT), blocked_peer(self, "bob", PORT + 1, "--no-discovery")
        ana.expect(rf"\* found a peer at \S+ but can't connect, a firewall there may be blocking port {PORT + 1}; "
                   "they can /update and /connect to you instead")
        time.sleep(5)
        bob.send(f"/connect 127.0.0.1:{PORT}")
        for peer, other in ((ana, "bob"), (bob, "ana")):
            peer.expect(rf"\* {other} joined")
        self.assertEqual(sum("found a peer" in line for line in ana.lines), 1, ana.lines)
        self.quit(ana, bob)

    def test_reactions(self):
        ana, bob = Peer(self, "ana", PORT, "--no-discovery"), Peer(self, "bob", PORT + 1, "--no-discovery")
        cyn = old_peer(self, "cyn", PORT + 2, "--no-discovery")
        for peer in (ana, bob, cyn):
            peer.expect(r"\* commands: .*")
        ana.send(f"/connect 127.0.0.1:{PORT + 1}")
        bob.send(f"/connect 127.0.0.1:{PORT}")
        for peer, other in ((ana, "bob"), (bob, "ana")):
            peer.expect(rf"\* {other} joined")
        for text in ("first", "second " + "x" * 40):
            bob.send(text)
            ana.expect(rf"\[\d\d:\d\d\] bob: {text}")
        ana.send("mine")
        bob.expect(r"\[\d\d:\d\d\] ana: mine")
        ana.send("/react :thumbsup:")
        ana.send("/react 💪 2")
        bob.send("/react 🎉")
        for peer in (ana, bob):
            peer.expect(rf'\* ana reacted 👍 to bob: "second {"x" * 32}…"  👍 1')
            peer.expect(r'\* ana reacted 💪 to bob: "first"  💪 1')
            peer.expect(r'\* bob reacted 🎉 to ana: "mine"  🎉 1')

        # Bob never hears cyn.
        ana.send(f"/connect 127.0.0.1:{PORT + 2}")
        ana.expect(r"\* connected to cyn, .*")
        cyn.send("hi")
        ana.expect(r"\[\d\d:\d\d\] cyn: hi")
        ana.send("/react ❤️")
        ana.expect(r'\* ana reacted ❤️  to cyn: "hi"  ❤️  1')
        bob.expect(r"\* ana reacted ❤️  to an earlier message")
        for peer in (ana, bob):
            self.assertEqual(sum("reacted" in line for line in peer.lines), 4, peer.lines)
            self.assertNotIn("\a", "".join(peer.lines))

        ana.send("/react ❤️")
        ana.expect(r'\* ana took back ❤️  from cyn: "hi"')
        bob.expect(r"\* ana took back ❤️  from an earlier message")
        ana.send("/react 💪 3")
        for peer in (ana, bob):
            peer.expect(r'\* ana took back 💪 from bob: "first"')
        ana.send("/react 🎉 3")
        bob.expect(r'\* ana reacted 🎉 to bob: "first"  🎉 1')
        bob.send("/react 👍 1")
        ana.expect(r'\* bob reacted 👍 to ana: "mine"  🎉 1  👍 1')
        cyn.send(f"/connect 127.0.0.1:{PORT}")
        for peer in (ana, cyn):
            if peer is ana:
                peer.send("/history")
            peer.expect(r"\[\d\d:\d\d\] bob: first  🎉 1")
            peer.expect(r"\[\d\d:\d\d\] bob: second x{40}  👍 1")
            peer.expect(r"\[\d\d:\d\d\] ana: mine  🎉 1  👍 1")

        self.quit(bob)
        ana.expect(r"\* bob left")
        self.quit(cyn)
        ana.expect(r"\* cyn left")
        ana.send("/react 👍 2")
        ana.expect(r"\* nobody has joined yet, so this may not have reached anyone")
        self.quit(ana)

    def test_sharing_reaches_those_who_are_here_and_those_who_come_later(self):
        ana, bob = Peer(self, "ana", PORT), Peer(self, "bob", PORT + 1)
        for peer, other in ((ana, "bob"), (bob, "ana")):
            peer.expect(rf"\* {other} joined")
        ana.send("/share")
        ana.expect(r"\* sharing a simulated signal, others can type /plot ana")
        ana.send("/share")
        ana.expect(r"\* you are already sharing.*")
        bob.expect(r"\* ana is sharing AI0, type /plot ana to see it")
        cyn = Peer(self, "cyn", PORT + 2)
        cyn.expect(r"\* ana is sharing AI0, type /plot ana to see it")
        cyn.send("/plot ana")
        cyn.expect(r"\* a plot needs a terminal to draw in")
        ana.send("/share off")
        for peer in (bob, cyn):
            peer.expect(r"\* ana stopped sharing AI0")
        ana.send("/share")
        for peer in (bob, cyn):
            peer.expect(r"\* ana is sharing AI0.*", count=2)
            peer.send("still here")
            ana.expect(r"\[\d\d:\d\d\] \w+: still here")
        self.quit(ana, bob, cyn)

    def test_any_client_can_show_and_use_the_chat(self):
        ana, bob = Peer(self, "ana", PORT), Peer(self, "bob", PORT + 1)
        for peer, other in ((ana, "bob"), (bob, "ana")):
            peer.expect(rf"\* {other} joined")
        bob.send("before " + "x" * 300)
        ana.expect(r"\[\d\d:\d\d\] bob: before x+")
        time.sleep(1)
        viewer = Viewer(self, PORT)
        viewer.expect(r"ready: \[\d\d:\d\d\] bob: before x{179}…")
        viewer.expect("not changed: .*")
        viewer.expect("Who: ana, bob")
        viewer.send("hello :tada:")
        viewer.expect("Send: sent")
        viewer.expect(r"chat: .* \| \[\d\d:\d\d\] ana: hello 🎉")
        bob.expect(r"\[\d\d:\d\d\] ana: hello 🎉")
        bob.send("/react 👍")
        viewer.expect(r"chat: .* \| \[\d\d:\d\d\] ana: hello 🎉  👍 1")
        for line, reason in (("/quit", "commands only work in the app"), (" ", "there is no text"),
                             ("x" * MAX_MESSAGE_BYTES, "too long")):
            viewer.send(line)
            viewer.expect(f"Send: not sent, {reason}")
        for i in range(20):
            bob.send(f"message {i}")
        viewer.expect("chat: " + r" \| ".join(rf"\[\d\d:\d\d\] bob: message {i}" for i in range(5, 20)))
        viewer.kill()
        bob.send("still here?")
        ana.expect(r"\[\d\d:\d\d\] bob: still here\?")
        for peer in (ana, bob):
            self.assertEqual(sum(line.endswith((" joined", " left")) for line in peer.lines), 1, peer.lines)
        self.quit(ana, bob)

    def test_peers_can_not_change_a_device(self):
        ana = Peer(self, "ana", PORT, "--no-discovery")
        ana.send("/share")
        ana.expect(r"\* sharing.*")
        meddler = Process(self, str(Path(__file__).with_name("meddler.py")), str(PORT))
        meddler.expect("done")
        self.assertEqual([line for line in meddler.lines if "Access denied" not in line], ["done"])
        self.quit(ana)

    def test_malformed_data_is_not_shown(self):
        entry = {"serial": "1", "name": "\x1b[1meve", "time": 0, "text": "old\x07"}
        history = json.dumps([5, {**entry, "text": 5}, entry, {**entry, "time": 1e11}])
        ana = Peer(self, "ana", PORT, "--no-discovery")
        rogue = Process(self, str(Path(__file__).with_name("rogue.py")), str(PORT + 1), history)
        broken = Process(self, str(Path(__file__).with_name("rogue.py")), str(PORT + 2), "[" * 100000)
        rogue.expect("ready")
        broken.expect("ready")
        ana.send(f"/connect 127.0.0.1:{PORT + 1}")
        ana.expect(r"\* connected to mal\ufffd\[31m lory, who can't hear you until .*")
        for data in (b"\xff\x00junk", b"{}", b'{"hears": [5]}', b'{"time": 0, "text": "\\u001b[2Jdone"}'):
            rogue.send(data.hex())
        for emoji in ("\x1b[2J", "👍👍", "👍"):
            rogue.send(json.dumps({"reaction": emoji, "serial": "2", "time": 0, "text": "fake"}).encode().hex())
        ana.expect(r"\* mal\ufffd\[31m lory reacted 👍 to an earlier message")
        ana.expect(r"\[\d\d:\d\d\] mal\ufffd\[31m lory: \ufffd\[2Jdone")
        ana.expect(r"\[\d+-\d\d-\d\d \d\d:\d\d\] \ufffd\[1meve: old\ufffd")
        self.assertEqual(sum("lory:" in line or "eve:" in line for line in ana.lines), 2, ana.lines)

        self.assertEqual(sum("reacted" in line for line in ana.lines), 1, ana.lines)

        ana.send(f"/connect 127.0.0.1:{PORT + 2}")
        ana.expect(r"\* connected to mal.*", count=2)
        broken.send(b'{"time": 0, "text": "still heard"}'.hex())
        ana.expect(r".* lory: still heard")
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
