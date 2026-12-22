"""Prints the chat and reads what the user types."""
import logging
import sys
import threading
import zlib
from datetime import date, datetime
from time import monotonic

from prompt_toolkit import PromptSession
from prompt_toolkit.application import get_app
from prompt_toolkit.filters import Condition, completion_is_selected, has_completions
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.patch_stdout import patch_stdout
from prompt_toolkit.styles import Style

from .emojis import MAX_FOUND, UNFINISHED, EmojiCompleter

log = logging.getLogger("opendaq_chat")

COLORS = (31, 32, 33, 34, 35, 36, 91, 92, 93, 94, 95, 96)
BELL_INTERVAL = 2
DIVIDER = "──── earlier messages above ────"


class PlainScreen:
    """For pipes: reads and prints plain lines."""

    can_plot = False

    def __init__(self, sound=True):
        self.sound = sound
        self._lock = threading.Lock()

    def __enter__(self):
        return self

    def __exit__(self, *error):
        pass

    def lines(self):
        return sys.stdin

    def notice(self, text):
        self._print(self._dim(f"* {text}"))

    def message(self, time, name, text):
        """Prints a message that has just come in."""
        self._print(self._bell() + self._message(time, name, text))

    def reaction(self, text):
        """Prints a reaction that has just come in."""
        self._print(self._bell() + self._dim(f"* {text}"))

    def own_message(self, time, name, text):
        pass

    def history(self, entries):
        if entries:
            self._print("\n".join([*map(self._past, entries), self._dim(DIVIDER)]))

    def _message(self, time, name, text):
        return f"[{time:%H:%M}] {self._name(name)}: {text}"

    def _bell(self):
        return ""

    def _name(self, name):
        return name

    def _dim(self, text):
        return text

    def _past(self, entry):
        time = datetime.fromtimestamp(entry.time)
        day = "" if time.date() == date.today() else f"{time:%Y-%m-%d} "
        return f"[{day}{time:%H:%M}] {self._name(entry.name)}: {entry.text}{entry.counts}"

    def _print(self, line):
        """Never raises, so a closed terminal can't stop the threads that call it."""
        try:
            with self._lock:
                print(line, flush=True)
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


class TerminalScreen(PlainScreen):
    """Prints above the line being typed, which own messages replace once they are sent."""

    can_plot = True

    def __init__(self, sound=True):
        super().__init__(sound)
        self._next_bell = 0

    def __enter__(self):
        self._session = PromptSession("> ", erase_when_done=True, completer=EmojiCompleter(),
                                      complete_while_typing=emoji_is_unfinished, key_bindings=completion_keys,
                                      rprompt=key_hint, style=Style([("bottom-toolbar", "noreverse")]))
        self._session.app.before_render += self._fit_list
        self._session.default_buffer.on_completions_changed += highlight_first
        self._patch = patch_stdout(raw=True)
        self._patch.__enter__()
        return self

    def __exit__(self, *error):
        self._patch.__exit__(*error)

    def _fit_list(self, app):
        # In a shorter terminal, prompt_toolkit shows an error instead of the line.
        rows = app.output.get_size().rows - (2 if self._session.bottom_toolbar else 1)
        self._session.reserve_space_for_menu = min(MAX_FOUND + 1, rows)

    def lines(self):
        while True:
            try:
                yield self._session.prompt()
            except EOFError:
                return

    def own_message(self, time, name, text):
        self._print(self._message(time, name, text))

    def _bell(self):
        now = monotonic()
        if not self.sound or now < self._next_bell:
            return ""
        self._next_bell = now + BELL_INTERVAL
        return "\a"

    def columns(self):
        return self._session.output.get_size().columns

    def plot(self, line):
        """Shows the line below the prompt, or nothing if it is None."""
        self._session.bottom_toolbar = line
        self._session.app.invalidate()

    def _name(self, name):
        color = COLORS[zlib.crc32(name.encode()) % len(COLORS)]
        return f"\x1b[{color}m{name}\x1b[0m"

    def _dim(self, text):
        return f"\x1b[2m{text}\x1b[0m"


def open_screen(sound):
    return (TerminalScreen if sys.stdin.isatty() and sys.stdout.isatty() else PlainScreen)(sound)
