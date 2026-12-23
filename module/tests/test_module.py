"""Runs the module in real host processes, against itself and against the Python app. They share a random room.

The module must be built first. OPENDAQ_CHAT_MODULE_PATH is the folder with it, module/build/modules by default.
"""
import json
import os
import socket
import sys
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("OPENDAQ_CHAT_TEST_PORT", "9800")

from test_app import PORT, PORTS_ARE_SHARED, TIMEOUT, WINDOWS, Process  # noqa: E402
from test_core import Core  # noqa: E402

MODULES = os.environ.get("OPENDAQ_CHAT_MODULE_PATH", str(ROOT / "module/build/modules"))


class Host(Process):
    def __init__(self, test, **env):
        super().__init__(test, str(Path(__file__).with_name("chat_host.py")), MODULES, **env)
        self._answers = 1
        self._answer(0)

    def _find(self, matches):
        with self._changed:
            found = []
            if not self._changed.wait_for(lambda: found.extend(matches()) or found, TIMEOUT):
                raise AssertionError("not found in:\n" + "\n".join(self.lines))
            return found[0]

    def _contents(self):
        return [json.loads(line) for line in self.lines if line.startswith("{")]

    def _answer(self, index):
        return self._find(lambda: [each for each in self._contents() if "chat" not in each][index:])

    def ask(self, *command):
        self.send(json.dumps(command))
        self._answers += 1
        return self._answer(self._answers - 1)

    def do(self, *command):
        answer = self.ask(*command)
        if "error" in answer:
            raise AssertionError(answer["error"])
        return answer["result"]

    def add(self, key, room, port, **config):
        self.do("add", key, {"Name": key, "Room": room, "Port": port, "Discovery": False, **config})
        return self.do("get", key, "Serial")

    def call(self, key, *call):
        return self.do("call", key, *call)

    def who(self, key):
        return {each["name"]: each["hears_me"] for each in json.loads(self.call(key, "Who"))}

    def events(self, key, event):
        return [each for each in self._contents() if each.get("chat") == key and each["event"] == event]

    def event(self, key, event, **contents):
        """Waits for an event with these contents and returns it."""
        return self._find(lambda: [each for each in self.events(key, event) if contents.items() <= each.items()])

    def message(self, key, text, own=False):
        return self._find(lambda: [each for each in self.events(key, "message")
                                   if each["message"]["text"] == text and each["own"] == own])


class ModuleTest(unittest.TestCase):
    def setUp(self):
        self.room = f"test-{uuid.uuid4().hex}"

    def core(self, name, port, discovery):
        core = Core.__new__(Core)
        Process.__init__(core, self, str(ROOT / "tests/core_peer.py"),
                         json.dumps([name, self.room, [port], discovery, 0, os.devnull]))
        core.serial = core.call("serial")
        return core

    def message_at(self, core, text):
        return core._wait(lambda: next((each for each in map(json.loads, core.lines) if each.get("event") == "message"
                                        and each["message"]["text"] == text and not each["own"]), None))

    def test_two_hosts(self):
        ana, bob = Host(self), Host(self)
        ana_serial, bob_serial = ana.add("ana", self.room, PORT), bob.add("bob", self.room, PORT + 1)
        self.assertTrue(ana.call("ana", "Send", "early"))
        self.assertTrue(ana.message("ana", "early", own=True)["alone"])
        self.assertTrue(ana.call("ana", "Connect", f"127.0.0.1:{PORT + 1}"))
        ana.event("ana", "connection", address=f"127.0.0.1:{PORT + 1}", name="bob", result="connected")
        self.assertEqual(bob.events("bob", "joined"), [])
        self.assertTrue(bob.call("bob", "Connect", f"127.0.0.1:{PORT}"))
        ana.event("ana", "joined", serial=bob_serial, name="bob")
        bob.event("bob", "joined", serial=ana_serial, name="ana")
        self.assertEqual(ana.who("ana"), {"ana": True, "bob": True})

        self.assertTrue(ana.call("ana", "Send", " h\u00ef \u2764\ufe0f\n\x1b[2J "))
        sent = ana.message("ana", "h\u00ef \u2764\ufe0f \ufffd[2J", own=True)
        self.assertFalse(sent["alone"])
        self.assertEqual(bob.message("bob", "h\u00ef \u2764\ufe0f \ufffd[2J")["message"], sent["message"])
        self.assertEqual(sent["message"]["serial"], ana_serial)
        for text in ("", " \n", "x" * 70000):
            self.assertFalse(ana.call("ana", "Send", text))
        for address in ("", "not an address", "host:0", "host:65536"):
            self.assertFalse(ana.call("ana", "Connect", address))

        self.assertTrue(ana.call("ana", "Connect", f"127.0.0.1:{PORT}"))
        ana.event("ana", "connection", result="myself")
        self.assertTrue(ana.call("ana", "Connect", f"127.0.0.1:{PORT + 1}"))
        ana.event("ana", "connection", result="already_connected")

        # The tree of the host only has the function block.
        self.assertEqual(ana.do("devices"), 0)
        bob.do("remove", "bob")
        ana.event("ana", "left", serial=bob_serial, name="bob")
        self.assertEqual(ana.who("ana"), {"ana": True})
        # The port is free again.
        bob.add("bob", self.room, PORT + 1)
        ana.call("ana", "Connect", f"127.0.0.1:{PORT + 1}")
        bob.call("bob", "Connect", f"127.0.0.1:{PORT}")
        bob.event("bob", "joined", name="ana")

    def check_with_app(self, host, core):
        mod_serial = host.do("get", "mod", "Serial")
        host.event("mod", "joined", serial=core.serial, name="app")
        core.event("joined", serial=mod_serial, name="mod")
        self.assertTrue(host.call("mod", "Send", "from the module \u2764\ufe0f"))
        sent = host.message("mod", "from the module \u2764\ufe0f", own=True)["message"]
        self.assertEqual(self.message_at(core, sent["text"])["message"], {**sent, "reactions": {}})
        self.assertTrue(core.call("send", "from the app"))
        got = host.message("mod", "from the app")["message"]
        self.assertEqual({**got, "reactions": {}}, core.call("history", 1)[0])
        # The module skips what it doesn't know.
        self.assertTrue(core.call("react", mod_serial, sent["time"], "\U0001f44d"))
        core.call("share", True)
        self.assertTrue(core.call("send", "after"))
        host.message("mod", "after")
        self.assertEqual(len(host.events("mod", "message")), 3)
        self.assertEqual([each["hears_me"] for each in core.call("who")], [True, True])

    def test_app_joins_the_module(self):
        host = Host(self)
        serial = host.add("mod", self.room, PORT, Discovery=True)
        core = self.core("app", PORT + 1, True)
        self.check_with_app(host, core)
        host.do("remove", "mod")
        core.event("left", serial=serial, name="mod")

    def test_module_joins_the_app(self):
        core = self.core("app", PORT + 1, True)
        time.sleep(2)
        host = Host(self)
        host.add("mod", self.room, PORT, Discovery=True)
        self.check_with_app(host, core)
        core.call("close")
        core.call("disconnect")
        host.event("mod", "left", serial=core.serial, name="app")
        self.assertEqual(host.who("mod"), {"mod": True})

    def test_two_chats_in_a_host_that_serves(self):
        host = Host(self)
        host.do("serve", PORT + 2)
        host.add("ana", self.room, PORT, Discovery=True)
        host.add("bob", self.room, PORT + 1, Discovery=True)
        host.event("ana", "joined", name="bob")
        host.event("bob", "joined", name="ana")
        host.call("ana", "Send", "hi")
        host.message("bob", "hi")
        host.do("remove", "ana")
        host.event("bob", "left", name="ana")
        # The host isn't in any room.
        host.call("bob", "Connect", f"127.0.0.1:{PORT + 2}")
        host.event("bob", "connection", result="not_a_peer")

    def test_stays_in_its_room(self):
        host = Host(self)
        host.add("ana", self.room, PORT, Discovery=True)
        host.add("eve", self.room + "x", PORT + 1, Discovery=True)
        host.call("ana", "Connect", f"127.0.0.1:{PORT + 1}")
        host.event("ana", "connection", result="not_a_peer")
        time.sleep(4)
        self.assertEqual((host.who("ana"), host.who("eve")), ({"ana": True}, {"eve": True}))

    @unittest.skipIf(WINDOWS, PORTS_ARE_SHARED)
    def test_port_that_is_taken(self):
        first, second = Host(self), Host(self)
        first.add("ana", self.room, PORT)
        self.assertIn("error", second.ask("add", "bob", {"Name": "bob", "Room": self.room, "Port": PORT, "Discovery": False}))
        second.add("bob", self.room, PORT + 1)

    def test_flood(self):
        host = Host(self)
        for key, port in (("ana", PORT), ("bob", PORT + 1)):
            host.add(key, self.room, port)
        host.call("ana", "Connect", f"127.0.0.1:{PORT + 1}")
        host.call("bob", "Connect", f"127.0.0.1:{PORT}")
        host.event("ana", "joined")
        host.event("bob", "joined")
        accepted = host.do("flood", "ana", 4, 5000)
        self.assertGreater(accepted, 100)
        self.assertLess(accepted, 20000)
        host._find(lambda: host.events("bob", "message")[accepted - 1:])
        self.assertEqual(len(host.events("ana", "message")), accepted)
        # The queue is empty again.
        self.assertTrue(host.call("ana", "Send", "last"))
        host.message("bob", "last")
        self.assertEqual(len(host.events("bob", "message")), accepted + 1)

    def test_removal_while_connecting(self):
        silent = socket.create_server(("127.0.0.1", PORT + 1))
        self.addCleanup(silent.close)
        host = Host(self)
        serial = host.add("ana", self.room, PORT)
        host.call("ana", "Connect", f"127.0.0.1:{PORT + 1}")
        time.sleep(0.3)
        host.do("remove", "ana")
        self.assertNotEqual(host.add("ana", self.room, PORT), serial)

    def test_malformed_messages(self):
        rogue = Process(self, str(ROOT / "tests/rogue.py"), str(PORT + 1), "[]", room=self.room)
        rogue.expect("ready")
        host = Host(self)
        serial = host.add("ana", self.room, PORT)
        host.call("ana", "Connect", f"127.0.0.1:{PORT + 1}")
        host.event("ana", "connection", name="mal\ufffd[31m lory", result="connected")
        bad = [b"", b"{", b"[]", b"7", b'"text"', b"[" * 60000, b'{"a":' * 10000, b'{"text": "no time"}', b'{"text": 1, "time": 1}',
               b'{"text": "x", "time": "1"}', b'{"text": "x", "time": -1}', b'{"text": "x", "time": 1e300}', b'{"text": "x", "time": 1e999}',
               b'{"text": "x", "time": NaN}', b'{"hears": 1}', b'{"hears": [1]}', b'{"hears": [[]]}', b'{"hears": {}}', b'{"new": "kind"}',
               b'{"reaction": "x", "serial": "y", "time": 1}', b'{"text": "' + b"x" * 70000 + b'", "time": 1}']
        for data in bad:
            rogue.send(data.hex())
        rogue.send(b'{"text": "a\xffb\xed\xa0\x80\xe2\x80\xaec", "time": 5, "more": {"x": [1]}}'.hex())
        message = host._find(lambda: host.events("ana", "message"))["message"]
        self.assertEqual((message["text"], message["time"]), ("a\ufffdb\ufffd\ufffd\ufffd\ufffdc", 5))
        rogue.send(json.dumps({"hears": [serial]}).encode().hex())
        host.event("ana", "joined")
        rogue.send(json.dumps({"hears": []}).encode().hex())
        host.event("ana", "left")
        self.assertEqual(len(host.events("ana", "message")), 1)


if __name__ == "__main__":
    unittest.main()
