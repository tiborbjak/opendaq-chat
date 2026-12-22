import os
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from opendaq_chat.cli import handle_line, restart_arguments
from opendaq_chat.commands import COMMANDS, LEAVE, command, hint
from opendaq_chat.core import Chat
from opendaq_chat.core.history import MAX_EMOJI


class CommandsTest(unittest.TestCase):
    def setUp(self):
        self.notices = []
        self.sent = []
        screen = SimpleNamespace(notice=self.notices.append,
                                 reaction=lambda text, entry, rings: self.notices.append(text))
        with mock.patch("opendaq_chat.core.chat.Server"):
            chat = Chat("ana", "", [], False, 0, os.devnull)
        chat.serial = "me"
        chat._server.send_reaction = self.sent.append
        chat._room = SimpleNamespace(alone=lambda: False)
        self.history = chat._history
        self.app = SimpleNamespace(screen=screen, chat=chat)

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

    def test_react_needs_one_emoji_and_a_message_from_someone_else(self):
        for argument in ("", " tada", " :nosuchthing:", " 👍👍", " 👍 👍", " 👍 0", " 👍 1 2"):
            handle_line(self.app, "/react" + argument)
        self.assertEqual([notice.partition(" [n],")[0] for notice in self.notices], ["usage: /react <emoji>"] * 7)
        self.notices.clear()
        self.history.add("me", "ana", datetime.now(), "my own")
        handle_line(self.app, "/react 👍")
        self.history.add("other", "bob", datetime.now(), "hi")
        handle_line(self.app, "/react 👍 2")
        self.assertEqual(self.notices, ["there is no message from someone else yet",
                                        "there aren't that many messages from someone else"])
        self.assertEqual(self.sent, [])

    def test_reacts_to_what_arrived_last_whatever_the_clocks_say(self):
        now = datetime.now()
        for name, skew in (("ahead", 3600), ("right", 0), ("behind", -3600)):
            self.history.add(name, name, now + timedelta(seconds=skew), "hi")
        for argument in ("👍", "👍 2", "👍 3"):
            handle_line(self.app, f"/react {argument}")
        self.assertEqual([reaction.serial for reaction in self.sent], ["behind", "right", "ahead"])

    def test_the_same_reaction_again_takes_it_back(self):
        self.history.add("other", "bob", datetime.now(), "hi")
        for _ in range(3):
            handle_line(self.app, "/react 👍")
        self.assertEqual([reaction.removed for reaction in self.sent], [False, True, False])
        self.assertEqual(self.notices[1:], ['ana took back 👍 from bob: "hi"', 'ana reacted 👍 to bob: "hi"  👍 1'])

    def test_reaction_over_the_limit_is_not_sent(self):
        self.history.add("other", "bob", datetime.now(), "hi")
        for n in range(MAX_EMOJI + 1):
            handle_line(self.app, f"/react {chr(0x1F600 + n)}")
        self.assertEqual(len(self.sent), MAX_EMOJI)
        self.assertEqual(self.notices[-1], "that message can't take more reactions")


class RestartTest(unittest.TestCase):
    def test_arguments_do_not_grow(self):
        arguments = ["--name", "ana"]
        for sound, flag in ((False, "--no-sound"), (True, "--sound"), (True, "--sound"), (False, "--no-sound")):
            arguments = restart_arguments(arguments, "--port" in arguments, 7430, sound)
            self.assertEqual(arguments, ["--name", "ana", "--port", "7430", flag])
