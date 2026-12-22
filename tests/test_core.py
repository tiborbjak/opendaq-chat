"""Uses the core without a frontend, and checks that the two only meet at its interface."""
import ast
import json
import os
import subprocess
import sys
import time
import unittest
import uuid
from pathlib import Path

from test_app import PORT, TIMEOUT, Process

APP = Path(__file__).resolve().parents[1] / "opendaq_chat"
SHARED = {"text.py", "emojis.py"}


class ImportTest(unittest.TestCase):
    def imports(self, file):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                yield from ((0, alias.name, "") for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                yield from ((node.level, node.module or "", alias.name) for alias in node.names)

    def test_frontend_only_uses_the_interface(self):
        files = [file for file in APP.glob("*.py") if file.name not in SHARED]
        self.assertGreater(len(files), 5)
        for file in files:
            for level, module, name in self.imports(file):
                with self.subTest(file=file.name, module=module, name=name):
                    self.assertNotEqual(module.partition(".")[0], "opendaq")
                    self.assertFalse(module.startswith(("opendaq_chat", "core.")))
                    if module == "core":
                        self.assertIn(name, ("Chat", "DEFAULT_PORT"))

    def test_core_does_not_know_the_frontend(self):
        for file in (APP / "core").glob("*.py"):
            for level, module, _ in self.imports(file):
                with self.subTest(file=file.name, module=module):
                    self.assertNotEqual(module.partition(".")[0], "opendaq_chat")
                    if level > 1:
                        self.assertIn(f"{module}.py", SHARED)
        code = "import sys, opendaq_chat.core; sys.exit('prompt_toolkit' in sys.modules)"
        self.assertEqual(subprocess.run([sys.executable, "-c", code], timeout=60).returncode, 0)


class Core(Process):
    """Runs the core in a process of its own, as two can't call each other's functions in one."""

    def __init__(self, test, name, port, room):
        super().__init__(test, str(Path(__file__).with_name("core_peer.py")),
                         json.dumps([name, room, [port], False, 0, os.devnull]))
        self.serial = self.call("serial")

    def _wait(self, find):
        with self._changed:
            if not self._changed.wait_for(lambda: find() is not None, TIMEOUT):
                raise AssertionError("not found in:\n" + "\n".join(self.lines))
            return find()

    def call(self, *call):
        def results():
            return [content["result"] for content in map(json.loads, self.lines) if "result" in content]

        count = len(results())
        self.send(json.dumps(call))
        self._wait(lambda: results()[count:] or None)
        return results()[count]

    def event(self, event, **contents):
        """Waits for an event with these contents and returns it."""
        expected = {"event": event, **contents}.items()
        return self._wait(lambda: next((each for each in map(json.loads, self.lines) if expected <= each.items()), None))


class TwoCoresTest(unittest.TestCase):
    def test_chat_react_share_and_leave(self):
        room = f"test-{uuid.uuid4().hex}"
        ana, bob = Core(self, "ana", PORT, room), Core(self, "bob", PORT + 1, room)
        self.assertTrue(ana.call("send", "early"))
        ana.event("message", own=True, alone=True)
        self.assertFalse(ana.call("connect", "not an address"))
        address = f"127.0.0.1:{PORT + 1}"
        self.assertTrue(ana.call("connect", address))
        ana.event("connection", address=address, name="bob", result="connected")
        ana.event("joined", serial=bob.serial, name="bob")
        bob.event("joined", serial=ana.serial, name="ana")
        [early] = bob.event("history_merged")["messages"]
        self.assertEqual((early["serial"], early["text"]), (ana.serial, "early"))

        self.assertTrue(bob.call("send", "hi :tada:\x1b"))
        message = bob.event("message", own=True, alone=False)["message"]
        ana.event("message", message=message, own=False)
        self.assertEqual((message["text"], message["reactions"]), ("hi :tada:\ufffd", {}))
        self.assertEqual(ana.call("received"), [message])
        self.assertEqual(ana.call("history", 1), [message])
        for removed, counts in ((False, {"👍": 1}), (True, {})):
            self.assertTrue(ana.call("react", message["serial"], message["time"], "👍"))
            for core in (ana, bob):
                shown = core.event("reaction", serial=ana.serial, emoji="👍", removed=removed, own=core is ana)
                self.assertEqual(shown["message"], {**message, "reactions": counts})
                self.assertEqual(core.call("reactions", message["serial"], message["time"]), counts)
        self.assertFalse(ana.call("react", message["serial"], 0, "👍"))
        self.assertFalse(ana.call("send", " ") or ana.call("send", "x" * 100000))

        bob.call("share", True)
        self.assertTrue(bob.call("sharing"))
        ana.event("sharing_started", name="bob", signal="AI0")
        self.assertEqual(ana.call("who"), [
            {"serial": ana.serial, "name": "ana", "me": True, "hears_me": True, "connected": True, "shares": ""},
            {"serial": bob.serial, "name": "bob", "me": False, "hears_me": True, "connected": True, "shares": "AI0"}])
        self.assertEqual(ana.call("watch", bob.serial), "AI0")
        deadline = time.monotonic() + TIMEOUT
        while not (value := ana.call("read_watched")) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual((type(value["value"]), value["unit"]), (float, "V"))
        bob.call("share", False)
        ana.event("sharing_stopped", name="bob", signal="AI0")
        self.assertEqual(ana.call("read_watched"), {})
        ana.event("watching_stopped", serial=bob.serial, name="bob", reason="stopped_sharing")
        self.assertEqual(ana.call("watch", bob.serial), "")

        bob.call("close")
        self.assertFalse(bob.call("wait_for_events"))
        bob.call("disconnect")
        ana.event("left", serial=bob.serial, name="bob")
        self.assertEqual(len(ana.call("who")), 1)


if __name__ == "__main__":
    unittest.main()
