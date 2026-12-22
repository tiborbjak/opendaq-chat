"""Prints the chat and reads what the user types."""
import io
import logging
import re
import sys
import threading
import zlib
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from datetime import date, datetime
from time import monotonic
from typing import NamedTuple
from unicodedata import east_asian_width

from prompt_toolkit import PromptSession
from prompt_toolkit.application import get_app
from prompt_toolkit.filters import Condition, completion_is_selected, has_completions
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.renderer import HeightIsUnknownError
from prompt_toolkit.styles import Style

from .emojis import MAX_FOUND, UNFINISHED, EmojiCompleter
from .messages import clean

try:
    import termios
except ImportError:  # on Windows
    termios = None

log = logging.getLogger("opendaq_chat")

COLORS = (31, 32, 33, 34, 35, 36, 91, 92, 93, 94, 95, 96)
BELL_INTERVAL = 2
DIVIDER = "──── earlier messages above ────"
COLOR_CODE = re.compile(r"\x1b\[\d*m")
MAX_REMEMBERED = 200


class Line(NamedTuple):
    text: str
    # Of the message in this line, if there is one.
    key: tuple | None = None
    counts: str = ""
    # Whether a separate line has told about a reaction since.
    outdated: bool = False


def rows_taken(line, columns):
    """Returns the fewest and the most rows the line can take. Terminals disagree on the width of many characters."""
    text = COLOR_CODE.sub("", line.text + line.counts)
    exact = sum(char < "\u0300" and east_asian_width(char) != "A" for char in text)
    unsure = len(text) - exact
    # A wide character that doesn't fit leaves the last column empty. A full row may or may not start another one.
    most = (exact + 2 * unsure) // max(columns - bool(unsure), 1) + 1
    return max(-(-exact // columns), 1), most


@contextmanager
def quiet_terminal():
    """Between two prompts, the terminal itself would show what is typed, and lose a Ctrl+D."""
    if termios is None:
        yield
        return
    before = termios.tcgetattr(sys.stdin)
    changed = before[:]
    changed[3] &= ~(termios.ECHO | termios.ICANON)
    termios.tcsetattr(sys.stdin, termios.TCSADRAIN, changed)
    try:
        yield
    finally:
        termios.tcsetattr(sys.stdin, termios.TCSADRAIN, before)


def past_text(entry, name):
    """Returns an earlier message as shown, with this for its author and without the reactions."""
    time = datetime.fromtimestamp(entry.time)
    day = "" if time.date() == date.today() else f"{time:%Y-%m-%d} "
    return f"[{day}{time:%H:%M}] {name}: {entry.text}"


class PlainScreen:
    """For pipes: reads and prints plain lines."""

    can_plot = False

    def __init__(self, sound=True):
        self.sound = sound
        self._lock = threading.RLock()  # a warning while printing is printed, too

    def __enter__(self):
        return self

    def __exit__(self, *error):
        pass

    def lines(self):
        return sys.stdin

    def notice(self, text):
        self._print([Line(self._dim(f"* {text}"))])

    def message(self, time, name, text, key=None):
        """Prints a message that has just come in."""
        self._print([self._message(time, name, text, key)], rings=True)

    def reaction(self, text, entry=None, rings=True):
        """Shows a new reaction, or one taken back, to the entry: at its message if possible, or else as this text."""
        self._print([Line(self._dim(f"* {text}"))], rings, entry)

    def own_message(self, time, name, text, key=None):
        pass

    def history(self, entries):
        if entries:
            self._print([*map(self._past, entries), Line(self._dim(DIVIDER))])

    def _message(self, time, name, text, key):
        return Line(f"[{time:%H:%M}] {self._name(name)}: {text}", key)

    def _name(self, name):
        return name

    def _dim(self, text):
        return text

    def _past(self, entry):
        return Line(past_text(entry, self._name(entry.name)), entry.key, entry.counts)

    def _print(self, lines, rings=False, entry=None):
        """Never raises, so a closed terminal can't stop the threads that call it."""
        try:
            with self._lock:
                print("\n".join(line.text + line.counts for line in lines), flush=True)
        except Exception:
            log.exception("could not print")


@Condition
def emoji_is_unfinished():
    return bool(UNFINISHED.search(get_app().current_buffer.document.text_before_cursor))


@Condition
def mark_was_moved():
    """Moving the mark puts its emoji into the line."""
    buffer = get_app().current_buffer
    return completion_is_selected() and buffer.document != buffer.complete_state.original_document


def key_hint():
    if not has_completions():
        return ""
    return "Tab or Enter picks" if mark_was_moved() else "Tab picks, Enter sends"


def highlight_first(buffer):
    """Shows what Tab picks. The typed line only changes once it is picked."""
    if buffer.complete_state:
        buffer.complete_state.go_to_index(0)


completion_keys = KeyBindings()


@completion_keys.add("enter", filter=mark_was_moved)
@completion_keys.add("tab", filter=completion_is_selected)
def pick(event):
    buffer = event.current_buffer
    buffer.apply_completion(buffer.complete_state.current_completion)


@completion_keys.add("escape", filter=has_completions, eager=True)
def close_list(event):
    event.current_buffer.cancel_completion()


class Stray(io.TextIOBase):
    """Prints what anything else in this process writes, so that the screen knows about every line."""

    def __init__(self, print_lines):
        self._print = print_lines

    def write(self, text):
        if text.strip():
            self._print([Line(clean(line)) for line in text.splitlines()])
        return len(text)


class TerminalScreen(PlainScreen):
    """Prints above the line being typed, which own messages replace once they are sent.

    Remembers the last lines, to change the one of a message when someone reacts to it. While a prompt is shown,
    only its event loop writes to the terminal.
    """

    can_plot = True

    def __init__(self, sound=True, counts=lambda key, default="": default):
        super().__init__(sound)
        self._next_bell = 0
        self._counts = counts
        self._prompting = False
        self._waiting = []
        self._size = None
        self._printed = []
        self._session = PromptSession("> ", erase_when_done=True, completer=EmojiCompleter(),
                                      complete_while_typing=emoji_is_unfinished, key_bindings=completion_keys,
                                      rprompt=key_hint, style=Style([("bottom-toolbar", "noreverse")]))
        self._session.app.before_render += self._fit_list
        self._session.default_buffer.on_completions_changed += highlight_first
        self._output = self._session.output

    def __enter__(self):
        self._contexts = ExitStack()
        for context in (quiet_terminal(), redirect_stdout(Stray(self._print)), redirect_stderr(Stray(self._print))):
            self._contexts.enter_context(context)
        return self

    def __exit__(self, *error):
        with self._lock:
            self._write_waiting(0)
        self._contexts.close()

    def _fit_list(self, app):
        self._check_size()
        # In a shorter terminal, prompt_toolkit shows an error instead of the line.
        rows = self._size.rows - (2 if self._session.bottom_toolbar else 1)
        self._session.reserve_space_for_menu = min(MAX_FOUND + 1, rows)

    def lines(self):
        while True:
            try:
                yield self._prompt()
            except EOFError:
                return

    def _prompt(self):
        with self._lock:
            self._prompting = True
        try:
            return self._session.prompt(pre_run=self._start_writing)
        finally:
            with self._lock:
                self._prompting = False
                self._write_waiting()

    def own_message(self, time, name, text, key=None):
        self._print([self._message(time, name, text, key)])

    def _print(self, lines, rings=False, entry=None):
        app = self._session.app
        with self._lock:
            self._waiting.append((self._bell() if rings else "", lines, entry))
            if not self._prompting:
                self._write_waiting()
            elif loop := app.loop:
                try:
                    loop.call_soon_threadsafe(self._start_writing, context=app.context)
                except RuntimeError:  # the prompt has just ended, and what waits is written after it
                    pass

    def _start_writing(self):
        self._session.app.create_background_task(self._write_above_prompt())

    async def _write_above_prompt(self):
        app = self._session.app
        # The answer tells which row the prompt starts in.
        await app.renderer.wait_for_cpr_responses()
        with self._lock:
            if not self._waiting or app.is_done:
                return
            try:
                above = app.renderer.rows_above_layout
            except HeightIsUnknownError:
                above = 0
            app.renderer.erase()
            self._write_waiting(above)
            app.renderer.request_absolute_cursor_position()
        app.invalidate()

    def _write_waiting(self, above=None):
        """Writes what waits, from the start of the row below this many. Between two prompts that number isn't known,
        and reactions wait for the next one. Never raises, so a closed terminal can't stop the threads that call it."""
        try:
            self._check_size()
            waiting, self._waiting = self._waiting, []
            for bell, lines, entry in waiting:
                if entry and above is None:
                    self._waiting.append((bell, lines, entry))
                    continue
                if entry and (change := self._take_change(entry, above)):
                    lines, rows = change
                    above -= rows
                    self._output.write_raw("\x1b[A\x1b[2K" * rows)
                else:
                    lines = [line._replace(counts=self._counts(line.key, line.counts)) for line in lines]
                self._output.write_raw(bell + "".join(f"{line.text}{line.counts}\r\n" for line in lines))
                self._printed = [*self._printed, *lines][-MAX_REMEMBERED:]
                if above is not None:
                    above += sum(rows_taken(line, self._size.columns)[0] for line in lines)
                    above = min(above, self._size.rows - 1)
            self._output.flush()
        except Exception:
            self._printed.clear()
            log.exception("could not print")

    def _take_change(self, entry, above):
        """Takes the last line with this message, and all below it, out of the printed ones.

        Returns them as they should be now, and the rows to write them over. That's nothing if the message was written
        after the reaction. Returns None if it isn't certain that they are all on the screen and how many rows they take.
        """
        at = next((n for n in reversed(range(len(self._printed))) if self._printed[n].key == entry.key), None)
        if at is None:
            return None
        line, *below = self._printed[at:]
        changed = line._replace(counts=self._counts(entry.key, entry.counts), outdated=False)
        if changed == line:
            return [], 0
        taken = [rows_taken(each, self._size.columns) for each in (line, *below)]
        rows = sum(most for _, most in taken)
        if rows > above or any(fewest != most for fewest, most in taken):
            self._printed[at] = line._replace(outdated=True)
            return None
        del self._printed[at:]
        return [changed, *below], rows

    def _check_size(self):
        """Forgets the lines when the size has changed, because the terminal may have wrapped them anew."""
        size = self._output.get_size()
        if size != self._size:
            self._size = size
            self._printed.clear()

    def _bell(self):
        now = monotonic()
        if not self.sound or now < self._next_bell:
            return ""
        self._next_bell = now + BELL_INTERVAL
        return "\a"

    def columns(self):
        return self._output.get_size().columns

    def plot(self, line):
        """Shows the line below the prompt, or nothing if it is None."""
        self._session.bottom_toolbar = line
        self._session.app.invalidate()

    def _name(self, name):
        color = COLORS[zlib.crc32(name.encode()) % len(COLORS)]
        return f"\x1b[{color}m{name}\x1b[0m"

    def _dim(self, text):
        return f"\x1b[2m{text}\x1b[0m"


def open_screen(sound, counts):
    """`counts` returns the reactions to the message with a key, or a default, as `History.counts` does."""
    return TerminalScreen(sound, counts) if sys.stdin.isatty() and sys.stdout.isatty() else PlainScreen(sound)
