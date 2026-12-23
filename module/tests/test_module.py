"""Runs the module in real host processes, against itself and against the Python app. They share a random room.

The module must be built first. OPENDAQ_CHAT_MODULE_PATH is the folder with it, module/build/modules by default.
"""
import importlib.util
import json
import os
import random
import socket
import sys
import time
import unittest
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("OPENDAQ_CHAT_TEST_PORT", "9800")

from test_app import PORT, PORTS_ARE_SHARED, TIMEOUT, WINDOWS, Process  # noqa: E402
from test_core import Core  # noqa: E402

from emoji import EMOJI_DATA  # noqa: E402

from opendaq_chat.core.history import MAX_EMOJI, MAX_ENTRIES, MAX_REACTORS, MAX_SHOWN, History  # noqa: E402
from opendaq_chat.core.messages import MAX_CLOCK_DIFFERENCE  # noqa: E402
from opendaq_chat.core.view import MAX_LENGTH, MAX_LINES, UPDATE_INTERVAL  # noqa: E402
from opendaq_chat.text import past_text, reaction_counts, shorten  # noqa: E402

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

    def history(self, key, count=MAX_ENTRIES):
        return json.loads(self.call(key, "History", count))

    def connect(self, key, *ports):
        """Connects to peers on this computer, one after the other."""
        for port in ports:
            address = f"127.0.0.1:{port}"
            self.call(key, "Connect", address)
            self.event(key, "connection", address=address, result="connected")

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

    def rogue(self, port, history="[]", *delay):
        rogue = Process(self, str(ROOT / "tests/rogue.py"), str(port), history, *map(str, delay), room=self.room)
        rogue.expect("ready")
        return rogue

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
        self.check_reactions(host, "mod", core, sent, got)
        # The module skips what it doesn't know.
        core.call("share", True)
        self.assertTrue(core.call("send", "after"))
        host.message("mod", "after")
        self.assertEqual(len(host.events("mod", "message")), 3)
        self.assertEqual([each["hears_me"] for each in core.call("who")], [True, True])

    def check_reactions(self, host, key, core, *messages):
        """Lets both react to these messages and take it back."""
        for message in messages:
            serial, sent = message["serial"], message["time"]
            mine, both = {"\u2764\ufe0f": 1}, {"\u2764\ufe0f": 1, "\U0001f44d\U0001f3fd": 1}
            steps = ((True, "\u2764\ufe0f", False, mine), (False, "\U0001f44d\U0001f3fd", False, both),
                     (True, "\u2764\ufe0f", True, {"\U0001f44d\U0001f3fd": 1}), (False, "\U0001f44d\U0001f3fd", True, {}))
            for by_module, emoji, removed, counts in steps:
                react = (lambda *args: host.call(key, "React", *args)) if by_module else (lambda *args: core.call("react", *args))
                self.assertTrue(react(serial, sent, emoji))
                contents = {"serial": host.do("get", key, "Serial") if by_module else core.serial, "emoji": emoji,
                            "name": key if by_module else "app", "removed": removed, "alone": False,
                            "message": {**message, "reactions": counts}}
                host.event(key, "reaction", own=by_module, **contents)
                core.event("reaction", own=not by_module, **contents)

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
        for key in ("ana", "bob"):
            host._find(lambda: host.events(key, "message")[accepted - 1:])
            self.assertEqual(len(host.events(key, "message")), accepted)
            shown = [each["at"] for each in host.events(key, "shown")]
            self.assertGreater(len(shown), 1)
            self.assertLessEqual(len(shown), (shown[-1] - shown[0]) / UPDATE_INTERVAL + 2)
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
        rogue = self.rogue(PORT + 1)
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

    def test_late_joiners_get_the_history_and_pass_it_on(self):
        ana, late = Host(self), Host(self)
        ana.add("ana", self.room, PORT)
        ana.call("ana", "Send", "from the module \u2764\ufe0f")
        ana.message("ana", "from the module \u2764\ufe0f", own=True)
        app, last = self.core("app", PORT + 1, False), self.core("last", PORT + 3, False)
        app.call("send", "from the app")
        ana.connect("ana", PORT + 1)
        self.assertEqual([each["text"] for each in ana.event("ana", "history_merged")["messages"]], ["from the app"])
        app.event("connection", result="connected") if app.call("connect", f"127.0.0.1:{PORT}") else self.fail()
        app.event("history_merged")
        ana.event("ana", "joined")
        messages = ana.history("ana")
        self.assertEqual([each["text"] for each in messages], ["from the module \u2764\ufe0f", "from the app"])
        for message in messages:
            self.assertTrue(ana.call("ana", "React", message["serial"], message["time"], "\U0001f389"))
            app.event("reaction", message={**message, "reactions": {"\U0001f389": 1}})
            self.assertTrue(app.call("react", message["serial"], message["time"], "\U0001f389"))
            message["reactions"] = {"\U0001f389": 2}
            ana.event("ana", "reaction", message=message)
        self.assertEqual(ana.history("ana"), messages)
        # Each of these only knows the one before it.
        late.add("late", self.room, PORT + 2)
        late.connect("late", PORT)
        self.assertEqual(late.event("late", "history_merged")["messages"], messages)
        last.call("connect", f"127.0.0.1:{PORT + 2}")
        self.assertEqual(last.event("history_merged")["messages"], messages)
        self.assertEqual(last.call("history", 5), messages)
        # The reactions of the others are known one by one, so a new one adds to them.
        self.assertTrue(last.call("react", messages[0]["serial"], messages[0]["time"], "\U0001f389"))
        late.connect("late", PORT + 3)
        last.call("react", messages[1]["serial"], messages[1]["time"], "\U0001f389")
        late.event("late", "reaction", name="last", message={**messages[1], "reactions": {"\U0001f389": 3}})
        self.assertEqual(late.history("late", 1), [{**messages[1], "reactions": {"\U0001f389": 3}}])
        self.assertEqual(late.history("late", 0) + late.history("late", -1), [])

    def test_merges_as_the_app_does(self):
        # As the app writes it. openDAQ reads more digits than these with an error in the last one.
        now = datetime.now().timestamp()
        good = {"serial": "a", "name": "ana", "time": now, "text": "good"}
        changes = [{"serial": 5}, {"serial": ""}, {"serial": "x" * 65}, {"name": None}, {"text": 5}, {"text": "x" * 70000},
                   {"time": "now"}, {"time": None}, {"time": -1}, {"time": now + MAX_CLOCK_DIFFERENCE + 3600},
                   {"serial": "\u202e"}, {"name": "\x1b" + "x" * 100, "text": "a\nb\u202e"}, {"time": 5, "more": [{}]}]
        good_reactions, emoji = {"\U0001f44d": ["x"]}, list(EMOJI_DATA)
        changes += [{"text": f"reactions {i}", "reactions": each} for i, each in enumerate((
            None, 5, "\U0001f44d", ["\U0001f44d"], {}, good_reactions, {"\U0001f44d" * 2: ["x"], "\x1b[2J": ["x"], "": ["x"]},
            {"\U0001f389": [], **good_reactions}, {"\U0001f389": "xy", "\U0001f4aa": {"x": 1}, "\U0001f525": None, **good_reactions},
            {"\U0001f44d": [5, None, ["x"], {}, "", "\x1b", "x" * 65, "x", "x"], "\u2764\ufe0f": ["y"]},
            {each: [f"z{n}" for n in range(MAX_REACTORS + 1)] for each in emoji[:MAX_EMOJI + 1]}))]
        missing = [{key: good[key] for key in good if key != left_out} for left_out in good]
        strange = [5, None, "text", [], [good], {}, True, 1.5, *missing, *({**good, **change} for change in changes), good]
        # Many have the same time, and some are the same message under another name.
        many = [{"serial": random.choice("ab"), "name": random.choice("xy"), "time": now - random.randrange(300),
                 "text": random.choice("cd"), "reactions": {
                     each: random.choices("uvwxyz", k=3) for each in random.sample(emoji[:30], random.randrange(8))}} for _ in range(MAX_ENTRIES + 50)]
        rejected = ["", "{}", "5", "[", "[" * 100000, "[PADDING]"]
        dumps = [json.dumps(strange), json.dumps(many[:120]), *rejected, json.dumps(many)]
        host, app, expected = Host(self), History(), []
        host.add("ana", self.room, PORT)
        for i, dump in enumerate(dumps):
            self.rogue(PORT + 1 + i, dump)
            host.connect("ana", PORT + 1 + i)
            if dump not in rejected:
                expected.append([entry.plain() for entry in app.merge(dump)])
                merged = host._find(lambda: host.events("ana", "history_merged")[len(expected) - 1:])
                self.assertEqual(merged["messages"], expected[-1])
            self.assertEqual(host.history("ana"), [entry.plain() for entry in app.last(MAX_ENTRIES)])
        self.assertEqual(len(host.history("ana")), MAX_ENTRIES)
        self.assertEqual(len(host.events("ana", "history_merged")), len(expected))

    def test_live_messages_while_the_history_is_fetched(self):
        now = time.time()
        # Only the newest of these are shown.
        messages = [{"serial": "SERIAL", "name": "mal\ufffd[31m lory", "time": now + i, "text": f"text {i}"}
                    for i in range(MAX_SHOWN + 5)]
        rogue = self.rogue(PORT + 1, json.dumps(messages), 3)
        bob = Host(self)
        bob.add("bob", self.room, PORT + 2)
        host = Host(self)
        host.add("ana", self.room, PORT)
        host.connect("ana", PORT + 1, PORT + 2)
        rogue.send(json.dumps(messages[-1]).encode().hex())
        host.message("ana", messages[-1]["text"])
        # The slow one doesn't keep the others waiting.
        bob.call("bob", "Send", "hi")
        host.message("ana", "hi")
        self.assertEqual(host.events("ana", "history_merged"), [])
        merged = host.event("ana", "history_merged")["messages"]
        self.assertEqual([each["text"] for each in merged], [f"text {i}" for i in range(4, MAX_SHOWN + 4)])
        for message in messages[3:5]:
            rogue.send(json.dumps(message).encode().hex())
        rogue.send(json.dumps({"text": "last", "time": now}).encode().hex())
        host.message("ana", "last")
        self.assertEqual([each["message"]["text"] for each in host.events("ana", "message")],
                         [messages[-1]["text"], "hi", "text 3", "last"])

    def test_removal_while_the_history_is_fetched(self):
        self.rogue(PORT + 1, "[]", 60)
        host = Host(self)
        serial = host.add("ana", self.room, PORT)
        host.connect("ana", PORT + 1)
        time.sleep(0.5)
        host.do("remove", "ana")
        self.assertNotEqual(host.add("ana", self.room, PORT), serial)

    def test_history_drops_the_oldest_to_fit(self):
        host = Host(self)
        host.add("ana", self.room, PORT)
        # Each of these takes up 60000 bytes, but only 20000 characters.
        texts = ["\u20ac" * 20000 + str(i) for i in range(6)]
        for text in texts:
            host.call("ana", "Send", text)
        host.message("ana", texts[-1], own=True)
        app = self.core("app", PORT + 1, False)
        app.call("connect", f"127.0.0.1:{PORT}")
        self.assertEqual([each["text"] for each in app.event("history_merged")["messages"]], texts[2:])

    def test_history_drops_reactions_before_messages(self):
        now, host = time.time(), Host(self)
        host.add("ana", self.room, PORT)
        # Each message has 10 kB of reactions.
        reactions = {emoji: [f"{i:064}" for i in range(MAX_REACTORS)] for emoji in "\U0001f44d\U0001f389\U0001f4aa"}
        for i in range(3):
            messages = [{"serial": "a", "name": "ana", "time": now + 10 * i + j, "text": "x", "reactions": reactions} for j in range(10)]
            self.rogue(PORT + 2 + i, json.dumps(messages, ensure_ascii=False))
            host.connect("ana", PORT + 2 + i)
            host._find(lambda: host.events("ana", "history_merged")[i:])
        app = self.core("app", PORT + 1, False)
        app.call("connect", f"127.0.0.1:{PORT}")
        app.event("history_merged")
        with_reactions = [bool(each["reactions"]) for each in app.call("history", 100)]
        self.assertEqual(len(with_reactions), 30)
        self.assertEqual(with_reactions, sorted(with_reactions))
        self.assertGreater(sum(with_reactions), 20)
        self.assertLess(sum(with_reactions), 30)

    def test_reactions(self):
        host, app = Host(self), self.core("app", PORT + 1, False)
        app.call("send", "old")
        serial = host.add("mod", self.room, PORT)
        host.connect("mod", PORT + 1)
        app.call("connect", f"127.0.0.1:{PORT}")
        [old] = host.event("mod", "history_merged")["messages"]
        host.event("mod", "joined")
        app.event("joined")
        self.check_reactions(host, "mod", app, old)

        # One that the app doesn't know, as it has only just connected to this rogue.
        rogue = self.rogue(PORT + 2)
        host.connect("mod", PORT + 2)
        rogue.send(json.dumps({"text": "only here", "time": time.time()}).encode().hex())
        message = host.message("mod", "only here")["message"]
        self.assertTrue(host.call("mod", "React", message["serial"], message["time"], "\U0001f44d"))
        app.event("reaction", serial=serial, emoji="\U0001f44d", removed=False, message={}, own=False)

        for bad in ((message["serial"], message["time"] + 1, "\U0001f44d"), ("x", message["time"], "\U0001f44d"),
                    (message["serial"], message["time"], ":tada:"), (message["serial"], message["time"], "\U0001f44d" * 2),
                    (message["serial"], message["time"], "")):
            self.assertFalse(host.call("mod", "React", *bad))
        others = [emoji for emoji in EMOJI_DATA if emoji != "\U0001f44d"][:MAX_EMOJI]
        self.assertEqual([host.call("mod", "React", message["serial"], message["time"], emoji) for emoji in others],
                         [True] * (MAX_EMOJI - 1) + [False])
        self.assertEqual(sum(host.history("mod", 1)[0]["reactions"].values()), MAX_EMOJI)

    def test_knows_the_same_emoji_as_the_app(self):
        path = ROOT / "module/tools/make_emojis.py"
        spec = importlib.util.spec_from_file_location("make_emojis", path)
        spec.loader.exec_module(tool := importlib.util.module_from_spec(spec))
        self.assertEqual(tool.HEADER.read_text(encoding="utf-8"), tool.make(), f"run {path}")

        # All of them, and what is almost one.
        known = list(EMOJI_DATA)
        texts = [*known, *(each[:-1] for each in known), *(each + "\ufe0f" for each in known), *(" " + each for each in known),
                 *(first + second for first, second in zip(known, known[1:])), *(f"{a} {b}" for a, b in zip(known, known[1:]))]
        rogue, host = self.rogue(PORT + 1), Host(self)
        host.add("ana", self.room, PORT)
        host.connect("ana", PORT + 1)
        for text in texts:
            rogue.send(json.dumps({"reaction": text, "serial": "x", "time": 1}).encode().hex())
        rogue.send(json.dumps({"text": "last", "time": 1}).encode().hex())
        host.message("ana", "last")
        self.assertEqual([each["emoji"] for each in host.events("ana", "reaction")], [text for text in texts if text in EMOJI_DATA])

    def test_chat_property_is_as_in_the_app(self):
        def expected(messages):
            return [shorten(past_text(SimpleNamespace(**each), each["name"]), MAX_LENGTH) + reaction_counts(each["reactions"])
                    for each in messages]

        now, midnight = time.time(), datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        times = [midnight - 1, midnight, *(random.uniform(0, now - 1e6) for _ in range(6)), *(now - 9 + i for i in range(MAX_LINES - 8))]
        lengths = [MAX_LENGTH - 25 + i for i in range(20)]
        messages = [{"serial": "a", "name": "\u017elu\u0165", "time": each, "text": "\u20ac{} " * 5 + "\u20ac" * random.choice(lengths),
                     "reactions": {emoji: ["x", "y"] for emoji in random.sample(list(EMOJI_DATA), 15)}} for each in times]
        rogue, host = self.rogue(PORT + 1, json.dumps(messages, ensure_ascii=False)), Host(self)
        host.add("ana", self.room, PORT)
        self.assertEqual(host.do("get", "ana", "Chat"), [])
        host.connect("ana", PORT + 1)
        shown = host.event("ana", "shown")["lines"]
        self.assertEqual(len(shown), MAX_LINES)
        self.assertEqual(shown, expected(host.history("ana", MAX_LINES)))

        # The handler answers from within the change.
        rogue.send(json.dumps({"text": "please answer", "time": now}).encode().hex())
        message = host.message("ana", "please answer")["message"]
        host.message("ana", "answered by the handler", own=True)
        for _ in range(2):
            host.call("ana", "React", message["serial"], message["time"], "\u2764\ufe0f")
            lines = expected(host.history("ana", MAX_LINES))
            host._find(lambda: [each for each in host.events("ana", "shown")[-1:] if each["lines"] == lines])
            self.assertEqual(host.do("get", "ana", "Chat"), lines)
        self.assertIn("error", host.ask("set", "ana", "Chat", []))

    def test_malformed_reactions(self):
        rogue, host = self.rogue(PORT + 1), Host(self)
        host.add("ana", self.room, PORT)
        host.connect("ana", PORT + 1)
        good = {"reaction": "\U0001f44d", "serial": "a", "time": 1}
        changes = [*({"reaction": bad} for bad in ("", "a", "\u200d", 5, None, ["\U0001f44d"], {})),
                   *({"serial": bad} for bad in ("", "x" * 65, "\x1b", 5, None, ["a"], {"a": 1})),
                   *({"time": bad} for bad in ("1", None, True, -1, float("nan"), 1e400, 10 ** 400, [1],
                                               time.time() + MAX_CLOCK_DIFFERENCE + 60))]
        missing = [{key: good[key] for key in good if key != left_out} for left_out in ("serial", "time")]
        for bad in (*missing, *({**good, **change} for change in changes)):
            for kind in ("reaction", "took_back"):
                rogue.send(json.dumps(bad).replace('"reaction"', f'"{kind}"').encode().hex())
        rogue.send(json.dumps(good).encode().hex())
        host.event("ana", "reaction", emoji="\U0001f44d", removed=False, message={})
        rogue.send(json.dumps(good).replace("reaction", "took_back").encode().hex())
        host.event("ana", "reaction", emoji="\U0001f44d", removed=True, message={})
        self.assertEqual(len(host.events("ana", "reaction")), 2)

        # The same again changes nothing, and neither does taking back what isn't there.
        now = time.time()
        rogue.send(json.dumps({"text": "hi", "time": now}).encode().hex())
        serial = host.message("ana", "hi")["message"]["serial"]
        for kind in ("took_back", "reaction", "reaction", "took_back", "took_back"):
            rogue.send(json.dumps({kind: "\U0001f44d", "serial": serial, "time": now}).encode().hex())
        rogue.send(json.dumps({"text": "last", "time": now}).encode().hex())
        host.message("ana", "last")
        self.assertEqual([each["message"]["reactions"] for each in host.events("ana", "reaction")[2:]], [{"\U0001f44d": 1}, {}])

    def test_times_are_the_same_as_in_the_app(self):
        now = time.time()
        times = [random.uniform(0, now * random.choice((1, 1e-3, 1e-6))) for _ in range(3000)]
        times += [now - random.uniform(0, 1e4) for _ in range(3000)] + list(range(5)) + [now // 1 - i / 1000 for i in range(1000)]
        # As the app writes them.
        times = [datetime.fromtimestamp(each).timestamp() for each in times]
        rogue, host = self.rogue(PORT + 1), Host(self)
        host.add("ana", self.room, PORT)
        host.connect("ana", PORT + 1)
        for i, each in enumerate(times):
            rogue.send(json.dumps({"time": each, "text": str(i)}).encode().hex())
        host.message("ana", str(len(times) - 1))
        self.assertEqual([each["message"]["time"] for each in host.events("ana", "message")], times)

        # Back again, and those that the module sets itself.
        for i in range(100):
            host.call("ana", "Send", f"own {i}")
        host.message("ana", "own 99", own=True)
        app = self.core("app", PORT + 2, False)
        app.call("connect", f"127.0.0.1:{PORT}")
        app.event("history_merged")
        kept = app.call("history", MAX_ENTRIES)
        self.assertEqual(kept, host.history("ana"))
        own = [each["message"]["time"] for each in host.events("ana", "message") if each["own"]]
        self.assertEqual([each["time"] for each in kept if each["text"].startswith("own")], own)


if __name__ == "__main__":
    unittest.main()
