import unittest
from types import SimpleNamespace
from unittest import mock

from opendaq_chat.cli import handle_line
from opendaq_chat.commands import COMMANDS, LEAVE, command, hint
from opendaq_chat.history import History


class CommandsTest(unittest.TestCase):
    def setUp(self):
        self.notices = []
        self.app = SimpleNamespace(screen=SimpleNamespace(notice=self.notices.append), history=History())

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

    def test_history_without_messages_or_a_valid_number(self):
        for argument in ("", " 5", " 0", " -1", " x", " " + "9" * 5000):
            handle_line(self.app, "/history" + argument)
        self.assertEqual(self.notices[:2], ["nothing has been said yet"] * 2)
        self.assertEqual([notice.partition(":")[0] for notice in self.notices[2:]], ["not a number of messages"] * 4)
