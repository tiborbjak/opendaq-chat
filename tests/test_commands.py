import unittest
from types import SimpleNamespace
from unittest import mock

from opendaq_chat.cli import handle_line
from opendaq_chat.commands import COMMANDS, LEAVE, command, hint


class CommandsTest(unittest.TestCase):
    def setUp(self):
        self.notices = []
        self.app = SimpleNamespace(screen=SimpleNamespace(notice=self.notices.append))

    def test_registering_is_all_a_command_needs(self):
        with mock.patch.dict(COMMANDS):
            @command("/wave <name>", "wave at someone")
            def wave(app, argument):
                app.screen.notice(f"waving at {argument}")

            handle_line(self.app, "/wave  ana and bob \n")
            self.assertEqual(self.notices, ["waving at ana and bob"])
            self.assertIn("/wave <name>", hint())
            handle_line(self.app, "/help")
        self.assertRegex("\n".join(self.notices), r"/wave <name> +wave at someone")

    def test_unknown_command_points_to_help(self):
        self.assertIsNone(handle_line(self.app, "/whoo is here"))
        self.assertEqual(self.notices, ["unknown command /whoo, type /help to see them all"])

    def test_quit_ends_the_app(self):
        self.assertEqual(handle_line(self.app, "/quit"), LEAVE)
