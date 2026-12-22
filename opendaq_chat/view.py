"""The chat as ordinary properties of my device, for clients that aren't chat apps, such as openDAQ's GUI."""
import logging
import threading
from collections import deque
from time import sleep

from .history import shorten
from .messages import clean, fits
from .ui import past_text

log = logging.getLogger("opendaq_chat")

# With more, the newest would be out of sight in the GUI. Every client and peer gets all of it on every change.
MAX_LINES = 15
MAX_LENGTH = 200
UPDATE_INTERVAL = 0.2
CLOSE_TIMEOUT = 5


class View:
    """Runs a thread that posts what clients send and updates what they see, so openDAQ's threads never wait."""

    def __init__(self, app, handle_line):
        self._app = app
        self._handle_line = handle_line
        self._to_post = deque()
        self._closing = False
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._app.server.offer(self._send, lambda *args: ", ".join([self._app.name, *self._app.room.names()]))
        self._thread.start()

    def close(self):
        self._closing = True
        self._app.history.changed.set()
        if self._thread.is_alive():
            self._thread.join(CLOSE_TIMEOUT)

    def _send(self, text="", *more):
        line = clean(str(text)).strip()
        if not line or line.startswith("/"):
            return "not sent, commands only work in the app" if line else "not sent, there is no text"
        if not fits(line):
            return "not sent, too long"
        self._to_post.append(line)
        self._app.history.changed.set()
        return "sent"

    def _run(self):
        shown = []
        while self._app.history.changed.wait() and not self._closing:
            self._app.history.changed.clear()
            try:
                while self._to_post:
                    self._handle_line(self._app, self._to_post.popleft())
                lines = [shorten(past_text(entry, entry.name), MAX_LENGTH) + entry.counts
                         for entry in self._app.history.last(MAX_LINES)]
                if lines != shown:
                    self._app.server.show(lines)
                    shown = lines
            except Exception:
                log.exception("could not update the view")
            sleep(UPDATE_INTERVAL)
