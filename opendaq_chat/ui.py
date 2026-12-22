"""Prints the chat and reads what the user types."""
import logging
import sys
import threading
import zlib

from prompt_toolkit import PromptSession
from prompt_toolkit.patch_stdout import patch_stdout

log = logging.getLogger("opendaq_chat")

COLORS = (31, 32, 33, 34, 35, 36, 91, 92, 93, 94, 95, 96)


class PlainScreen:
    """For pipes: reads and prints plain lines."""

    def __init__(self):
        self._lock = threading.Lock()

    def __enter__(self):
        return self

    def __exit__(self, *error):
        pass

    def lines(self):
        return sys.stdin

    def notice(self, text):
        self._print(f"* {text}")

    def message(self, time, name, text):
        self._print(f"[{time:%H:%M}] {name}: {text}")

    def own_message(self, time, name, text):
        pass

    def _print(self, line):
        """Never raises, so a closed terminal can't stop the threads that call it."""
        try:
            with self._lock:
                print(line, flush=True)
        except Exception:
            log.exception("could not print")


class TerminalScreen(PlainScreen):
    """Prints above the line being typed, which own messages replace once they are sent."""

    def __enter__(self):
        self._session = PromptSession("> ", erase_when_done=True)
        self._patch = patch_stdout(raw=True)
        self._patch.__enter__()
        return self

    def __exit__(self, *error):
        self._patch.__exit__(*error)

    def lines(self):
        while True:
            try:
                yield self._session.prompt()
            except EOFError:
                return

    def notice(self, text):
        self._print(f"\x1b[2m* {text}\x1b[0m")

    def message(self, time, name, text):
        color = COLORS[zlib.crc32(name.encode()) % len(COLORS)]
        super().message(time, f"\x1b[{color}m{name}\x1b[0m", text)

    own_message = message


def open_screen():
    return TerminalScreen() if sys.stdin.isatty() and sys.stdout.isatty() else PlainScreen()
