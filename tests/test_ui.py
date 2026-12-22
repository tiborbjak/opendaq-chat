import io
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from unittest import mock

from prompt_toolkit.application import create_app_session
from prompt_toolkit.output import DummyOutput

from opendaq_chat.core.history import Entry
from opendaq_chat.ui import BELL_INTERVAL, Line, PlainScreen, TerminalScreen, rows_taken

NOW = datetime.now()


class BellTest(unittest.TestCase):
    def setUp(self):
        clock = mock.patch("opendaq_chat.ui.monotonic", return_value=100)
        self.clock = clock.start()
        self.addCleanup(clock.stop)

        self.written = io.StringIO()
        output = DummyOutput()
        output.write_raw = self.written.write
        session = create_app_session(output=output)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)

    def rings(self, show, *args):
        before = len(self.written.getvalue())
        with redirect_stdout(self.written):
            show(*args)
        written = self.written.getvalue()[before:]
        self.assertTrue(written)
        return written.count("\a")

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


class RowsTest(unittest.TestCase):
    def test_counts_rows_only_where_terminals_agree(self):
        for text, fewest, most in (("", 1, 1), ("x" * 9, 1, 1), ("ž" * 9, 1, 1), ("x" * 11, 2, 2), ("x" * 10, 1, 2),
                                   ("xxxx❤️", 1, 1), ("xxxxxx❤️", 1, 2), ("👍👍👍👍", 1, 1), ("🇸🇮" * 5, 1, 3),
                                   ("x" * 11 + "👍", 2, 2)):
            with self.subTest(text=text):
                self.assertEqual(rows_taken(Line(f"\x1b[31m{text}\x1b[0m"), 10), (fewest, most))
        self.assertEqual(rows_taken(Line("x" * 8, counts="  y 1"), 10), (2, 2))
