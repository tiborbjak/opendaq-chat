"""Checks what a real terminal emulator, GNU screen, shows when someone reacts to a message."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

if sys.platform == "win32" or not shutil.which("screen"):
    raise unittest.SkipTest("needs GNU screen")

import fcntl
import struct
import termios

from prompt_toolkit.utils import get_cwidth

from test_app import PORT, TIMEOUT, Peer, Viewer
from test_terminal import TerminalPeer

LONG = "x" * 65  # with the time and the name, 2 columns less than a row


def cells(text):
    """Returns the text as screen's hardcopy has it: the low byte of each character, and 0xff after a wide one."""
    return "".join(chr(ord(char) & 0xff) + "\xff" * (get_cwidth(char) - 1) for char in text)


class InScreen(TerminalPeer):
    """Runs a command in GNU screen, which runs in a terminal of its own."""

    def __init__(self, test, command, rows=24):
        self._folder = tempfile.mkdtemp(prefix="chat")  # private, as screen demands for its socket
        test.addCleanup(shutil.rmtree, self._folder, ignore_errors=True)
        self._env = {**os.environ, "SCREENDIR": self._folder, "LC_ALL": "C.UTF-8"}
        super().__init__(test, None, None, rows, SCREENDIR=self._folder, LC_ALL="C.UTF-8",
                         command=["screen", "-U", "-c", "/dev/null", "-S", "chat", *command])

    def _clean_up(self):
        self._control("quit")
        super()._clean_up()

    def _control(self, *command):
        subprocess.run(["screen", "-S", "chat", "-X", *command], env=self._env, timeout=TIMEOUT,
                       stdout=subprocess.DEVNULL)

    def screen(self, *options):
        """Returns what is visible, or with "-h" the scrollback, too."""
        copy = Path(self._folder, "copy")
        copy.unlink(missing_ok=True)
        self._control("hardcopy", *options, str(copy))
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline and not (copy.exists() and copy.stat().st_size):
            time.sleep(0.01)
        lines = copy.read_text("latin-1").split("\n") if copy.exists() else []
        return "\n".join(line.rstrip(" ") for line in lines).rstrip("\n")

    def resize(self, rows, columns):
        fcntl.ioctl(self._master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))


class Chat(InScreen):
    """The screen of the app without openDAQ."""

    def __init__(self, test, rows=24):
        folder = tempfile.TemporaryDirectory()
        test.addCleanup(folder.cleanup)
        pipe = f"{folder.name}/pipe"
        os.mkfifo(pipe)
        super().__init__(test, [sys.executable, str(Path(__file__).with_name("screen_app.py")), pipe], rows)
        self._pipe = open(os.open(pipe, os.O_RDWR), "w", encoding="utf-8")  # doesn't block if the app has failed
        test.addCleanup(self._pipe.close)
        self.shows("before the app", ">")

    def run(self, line):
        self._pipe.write(line + "\n")
        self._pipe.flush()

    def shows(self, *lines, options=()):
        """Waits until the screen shows exactly these lines."""
        expected = "\n".join(map(cells, lines))
        deadline = time.monotonic() + TIMEOUT
        while (shown := self.screen(*options)) != expected:
            if time.monotonic() > deadline:
                raise AssertionError(f"expected:\n{expected}\n\nshown:\n{shown}")
            time.sleep(0.05)


class InlineTest(unittest.TestCase):
    def test_changes_the_message_and_nothing_else(self):
        chat = Chat(self)
        chat.run("say(1, 'morning!'); say(2, 'hi', 'ana')")
        chat.type("half-typed")
        chat.shows("before the app", "[13:40] bob: morning!", "[13:40] ana: hi", "> half-typed")
        chat.run("react(1); react(1, who='dee'); react(1, '🎉'); react(2, '❤️', name='ana'); screen.notice('dee left')")
        chat.expect_screen("dee left\n> half-typed$")
        self.assertRegex(chat.screen(), "^before the app\n" + re.escape(cells("[13:40] bob: morning!  👍 2  🎉 1"))
                         + "\n\\[13:40\\] ana: hi  .{1,2}  1\n\\* dee left\n> half-typed$")
        chat.run("react(1, removed=True); react(1, '🎉', removed=True); react(2, '❤️', name='ana', removed=True)")
        chat.shows("before the app", "[13:40] bob: morning!  👍 1", "[13:40] ana: hi", "* dee left", "> half-typed")

    def test_long_messages(self):
        chat = Chat(self)
        chat.run(f"say(1, '{LONG}'); say(2, 'y' * 150); say(3, 'z' * 67); say(4, 'last')")
        head, last = f"[13:40] bob: {LONG}", "[13:40] bob: last"
        long = ["[13:40] bob: " + "y" * 67, "y" * 80, "yyy"]
        chat.shows("before the app", head, *long, "[13:40] bob: " + "z" * 67, last, ">")
        # The full row might or might not have started another one, so nothing above it can be changed.
        chat.run("react(1)")
        separate = f'* cyn reacted 👍 to bob: "{"x" * 39}…"  👍 1'
        full = "[13:40] bob: " + "z" * 67
        chat.shows("before the app", head, *long, full, last, separate, ">")
        chat.run("screen.history(history.last(2)[:1] + history.last(4)[:2] + history.last(1))")
        chat.expect_screen("earlier messages")
        divider = "──── earlier messages above ────"
        shown = ["before the app", head, *long, full, last, separate, full]
        chat.shows(*shown, head, "👍 1", *long, last, divider, ">")
        chat.run("react(1, removed=True); react(2)")
        chat.shows(*shown, head, *long[:2], "yyy  👍 1", last, divider, ">")

    def test_only_the_latest_copy_changes(self):
        chat = Chat(self)
        divider = "──── earlier messages above ────"
        chat.run("say(1, 'one'); say(2, 'two'); screen.history(history.last(20))")
        chat.expect_screen("earlier messages above")
        chat.run("react(1)")
        chat.shows("before the app", "[13:40] bob: one", "[13:40] bob: two",
                   "[13:40] bob: one  👍 1", "[13:40] bob: two", divider, ">")

    def test_scrolled_off_or_unknown(self):
        chat = Chat(self, rows=8)
        chat.run("[say(n, str(n)) for n in range(1, 10)]")
        every = [f"[13:40] bob: {n}" for n in range(1, 10)]
        chat.shows(*every[2:], ">")
        chat.run("react(3)")
        every[2] += "  👍 1"
        chat.shows(*every[2:], ">")
        chat.run("react(2); react(99)")
        after = ['* cyn reacted 👍 to bob: "2"  👍 1', "* cyn reacted 👍 to an earlier message", ">"]
        chat.shows(*every[4:], *after)
        chat.run("react(2, removed=True)")
        after.insert(-1, '* cyn took back 👍 from bob: "2"')
        chat.shows(*every[5:], *after)
        chat.shows("before the app", *every, *after, options=["-h"])
        # The first message on the screen gets longer than its row, which moves everything up by one.
        chat.run(f"say(20, '{LONG}'); [say(n, str(n)) for n in range(21, 27)]")
        more = [f"[13:40] bob: {n}" for n in range(21, 27)]
        long = [f"[13:40] bob: {LONG}", "👍 1"]
        chat.shows(long[0], *more, ">")
        chat.run("react(20)")
        chat.shows(long[1], *more, ">")
        chat.shows("before the app", *every, *after[:-1], *long, *more, ">", options=["-h"])

    def test_reaction_that_the_message_was_already_written_with(self):
        chat = Chat(self, rows=5)
        chat.run("say_reacted(1, 'one'); [say(n, str(n)) for n in range(2, 9)]")
        chat.expect_screen("bob: 8")
        chat.run("react(1); screen.notice('done')")
        chat.shows("before the app", "[13:40] bob: one  👍 1", *(f"[13:40] bob: {n}" for n in range(2, 9)), "* done",
                   ">", options=["-h"])

    def test_after_a_resize(self):
        chat = Chat(self)
        chat.run("say(1, 'one')")
        chat.shows("before the app", "[13:40] bob: one", ">")
        chat.resize(24, 60)
        time.sleep(1)
        chat.run("say(2, 'two'); react(2); react(1)")
        chat.shows("before the app", "[13:40] bob: one", "[13:40] bob: two  👍 1",
                   '* cyn reacted 👍 to bob: "one"  👍 1', ">")

    def test_after_the_screen_was_cleared(self):
        chat = Chat(self)
        chat.run("say(1, 'one'); say(2, 'two')")
        chat.shows("before the app", "[13:40] bob: one", "[13:40] bob: two", ">")
        chat.type("\x0c")
        chat.shows(">")
        chat.run("say(3, 'three'); react(2); react(3)")
        chat.shows("[13:40] bob: three  👍 1", '* cyn reacted 👍 to bob: "two"  👍 1', ">")

    def test_with_the_emoji_list_and_a_plot(self):
        chat = Chat(self, rows=16)
        chat.run("say(1, 'one'); screen.plot('the plot')")
        chat.type("go :bic")
        chat.expect_screen("(?s)> go :bic.*flexed_biceps.*the plot$")
        before = chat.screen()
        chat.run("react(1)")
        chat.expect_screen(re.escape(cells("bob: one  👍 1")))
        chat.expect_screen("(?s)> go :bic.*flexed_biceps.*the plot$")
        self.assertEqual(chat.screen(), before.replace("bob: one", cells("bob: one  👍 1")))

    def test_typing_during_a_command(self):
        chat = Chat(self)
        chat.run("say(1, 'one'); say(2, 'two')")
        chat.shows("before the app", "[13:40] bob: one", "[13:40] bob: two", ">")
        chat.type("import time; screen.notice('wait'); time.sleep(2); react(1); screen.notice('done')\r")
        chat.expect_screen("wait")
        chat.type("say(3, 'three')\rmore")
        chat.run("react(2)")
        chat.shows("before the app", "[13:40] bob: one  👍 1", "[13:40] bob: two  👍 1", "* wait", "* done",
                   "[13:40] bob: three", "> more")

    def test_other_output_is_counted(self):
        chat = Chat(self)
        chat.run("say(1, 'one'); print('stray'); print('error', file=sys.stderr); react(1)")
        chat.shows("before the app", "[13:40] bob: one  👍 1", "stray", "error", ">")

    def test_many_threads(self):
        chat = Chat(self)
        chat.type("half")
        chat.run("in_threads(lambda t: [(say(n, f'<{n}>'), react(n)) for n in range(t * 10, t * 10 + 10)], 6)")
        chat.run("screen.notice('done')")
        chat.expect_screen("done\n> half$")
        lines = chat.screen("-h").split("\n")
        self.assertEqual([lines[0], lines[-1]], ["before the app", "> half"])
        self.assertTrue(any(line.endswith(cells(">  👍 1")) for line in lines), lines)
        for n in range(60):
            message = cells(f"[13:40] bob: <{n}>")
            separate = cells(f'* cyn reacted 👍 to bob: "<{n}>"  👍 1')
            self.assertEqual(sum(line.startswith(message) for line in lines), 1, (n, lines))
            self.assertEqual(lines.count(message + cells("  👍 1")) + lines.count(separate), 1, (n, lines))
        self.assertEqual(len(lines), 63 + sum("reacted" in line for line in lines), lines)

    def test_terminal_that_does_not_tell_the_position(self):
        chat = TerminalPeer(self, None, None, command=["env", "PROMPT_TOOLKIT_NO_CPR=1", sys.executable, str(
            Path(__file__).with_name("screen_app.py")), "/dev/null"])
        chat.expect_screen("\n>")
        chat.type("say(1, 'one'); react(1)\r")
        chat.expect_screen(r'bob: one\n\* cyn reacted 👍 to bob: "one"  👍 1\n>')

    def test_real_peers(self):
        bob = Peer(self, "bob", PORT + 1)
        ana = InScreen(self, [sys.executable, "-m", "opendaq_chat", "--name", "ana", "--port", str(PORT)])
        ana.expect_screen("bob joined")
        bob.expect(r"\* ana joined")
        bob.send("/share")
        ana.expect_screen("bob is sharing")
        ana.type("/plot bob\r")
        ana.expect_screen("bob's AI0")
        bob.send("morning!")
        ana.expect_screen(r"bob: morning!\n>")
        ana.type("hi\r")
        bob.expect(r"\[\d\d:\d\d\] ana: hi")
        ana.type("/react :thumbsup:\r")
        bob.expect(r'\* ana reacted 👍 to bob: "morning!"  👍 1')
        ana.type("half-typed")
        bob.send("/react 🎉")
        thumb, tada = cells("  👍 1"), cells("  🎉 1")
        ana.expect_screen(rf"bob: morning!{thumb}\n\[\d\d:\d\d\] ana: hi{tada}\n> half-typed\n+bob's AI0")
        bob.send("/react 🎉")
        ana.expect_screen(rf"bob: morning!{thumb}\n\[\d\d:\d\d\] ana: hi\n> half-typed\n+bob's AI0")
        self.assertNotIn("react", ana.screen("-h").partition("bob joined")[2])

    def test_reaction_to_what_a_client_sent(self):
        bob = Peer(self, "bob", PORT + 1)
        ana = InScreen(self, [sys.executable, "-m", "opendaq_chat", "--name", "ana", "--port", str(PORT)])
        ana.expect_screen("bob joined")
        bob.expect(r"\* ana joined")
        ana.type("half-typed")
        Viewer(self, PORT).send("sent by a client")
        bob.expect(r"\[\d\d:\d\d\] ana: sent by a client")
        bob.send("/react 🎉")
        ana.expect_screen(rf"ana: sent by a client{cells('  🎉 1')}\n> half-typed")


if __name__ == "__main__":
    unittest.main()
