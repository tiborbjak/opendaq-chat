import io
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from unittest import mock

from opendaq_chat.history import Entry
from opendaq_chat.ui import BELL_INTERVAL, PlainScreen, TerminalScreen

NOW = datetime.now()


class BellTest(unittest.TestCase):
    def setUp(self):
        clock = mock.patch("opendaq_chat.ui.monotonic", return_value=100)
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def rings(self, show, *args):
        with redirect_stdout(io.StringIO()) as output:
            show(*args)
        self.assertTrue(output.getvalue())
        return output.getvalue().count("\a")

    def test_only_what_comes_in_rings(self):
        screen = TerminalScreen()
        self.assertEqual(self.rings(screen.own_message, NOW, "ana", "hi"), 0)
        self.assertEqual(self.rings(screen.notice, "bob joined"), 0)
        self.assertEqual(self.rings(screen.history, [Entry("b", "bob", 0, "old")]), 0)
        self.assertEqual(self.rings(screen.message, NOW, "bob", "hi"), 1)
        self.clock.return_value += BELL_INTERVAL
        self.assertEqual(self.rings(screen.reaction, "bob reacted"), 1)

    def test_rings_at_most_once_per_interval(self):
        screen = TerminalScreen()
        rings = []
        for _ in range(9):
            rings.append(self.rings(screen.message, NOW, "bob", "hi"))
            self.clock.return_value += BELL_INTERVAL / 4
        self.assertEqual(rings, [1, 0, 0, 0, 1, 0, 0, 0, 1])

    def test_silent_when_off_or_piped(self):
        for screen in (TerminalScreen(sound=False), PlainScreen()):
            self.assertEqual(self.rings(screen.message, NOW, "bob", "hi"), 0)
            self.assertEqual(self.rings(screen.reaction, "bob reacted"), 0)
