"""The interface of the core: all that a frontend needs, and all that it may use."""
import threading
import uuid
from collections import deque

import opendaq as daq

from ..emojis import is_emoji
from ..text import clean, clean_name
from .history import History
from .messages import Reaction, fits
from .room import Room, client_instance
from .server import Server
from .signals import Watch, shared_name
from .view import View


def room_id(room):
    """Returns the manufacturer that peers in this room have. The prefix keeps real devices out of any room."""
    return f"opendaq-chat-{room}" if room else "opendaq-chat"


class Chat:
    """One user in a room. AGENTS.md describes the interface, with all events and what each part would be in a module.

    All arguments, results and events are numbers, strings and booleans, or lists and dicts of them.
    Nothing calls the frontend: events wait until it reads them in a thread of its own, so a slow one can't block the
    threads that serve the peers. The calls work from any thread.
    """

    def __init__(self, name, room, ports, discovery, version, log_path):
        """Serves on the first of the ports that is free. Raises RuntimeError if none is.

        `room` is any text, or "" for the default room. Peers compare `version`, which is 0 if it isn't known.
        """
        self.name = clean_name(name)
        self.serial = uuid.uuid4().hex
        self._room_id = room_id(room)
        self._discovery = discovery
        self._version = version or None
        self._log_sink = daq.BasicFileLoggerSink(log_path)
        self._history = History()
        self._server = Server(self.name, self.serial, self._room_id, ports, discovery, self._history, self._log_sink)
        self.port = self._server.port
        self._room = self._view = self._watched = None
        self._events = deque()
        self._happened = threading.Event()
        self._closed = False

    def start(self):
        """Starts to look for peers. Until then, only `close` works."""
        self._room = Room(client_instance(self._log_sink), self._room_id, self.serial, self._emit,
                          self._server.send_hears, self._discovery, self._history, self._version, self._server)
        self._view = View(self._server, self._room, self._history, self.send)
        self._view.start()
        self._room.start()

    def close(self):
        """Leaves the room. What has happened until then can still be read."""
        for part in (self._view, self._room):
            if part:
                part.close()
        self._closed = True
        self._happened.set()

    def disconnect(self):
        """Drops all connections and frees the port, after `close`. Not needed when the process ends anyway."""
        self._room.disconnect()
        self._server.stop()

    def send(self, text):
        """Returns whether the text was sent, which it isn't if it is empty or too long."""
        text = clean(text).strip()
        if not text or not fits(text):
            return False
        sent = self._server.send(text)
        self._emit("message", message=self._history.message(self.serial, self.name, sent.timestamp(), text), own=True,
                   alone=self._room.alone())
        return True

    def react(self, serial, time, emoji):
        """Reacts to a message, or takes the same reaction back. Returns whether that was possible."""
        entry = self._history.find(serial, time)
        if entry is None or not is_emoji(emoji):
            return False
        reaction = Reaction(emoji, serial, time, removed=self.serial in entry.reactions.get(emoji, ()))
        entry, changed = self._history.react(self.serial, reaction)
        if changed:
            self._server.send_reaction(reaction)
            self._emit("reaction", serial=self.serial, name=self.name, emoji=emoji, removed=reaction.removed,
                       message=entry.plain(), own=True, alone=self._room.alone())
        return changed

    def connect(self, address):
        """Connects to `host[:port]` in the background. Returns False if that isn't an address."""
        try:
            self._room.connect(address)
        except ValueError:
            return False
        return True

    @property
    def sharing(self):
        return self._server.shared_signal() is not None

    def share(self, on):
        """Lets others read a simulated signal, or no longer."""
        if on and not self.sharing:
            self._server.share()
        elif not on:
            self._server.unshare()

    def who(self):
        """Returns everyone who is here, me first, with their `serial`, `name`, `me`, `hears_me`, `connected`: whether
        I'm connected to them, which it takes to see a signal, and `shares`: the name of their signal or ""."""
        me = {"serial": self.serial, "name": self.name, "me": True, "hears_me": True, "connected": True,
              "shares": shared_name(self._server)}
        return [me, *self._room.people()]

    def history(self, count):
        """Returns the last messages, by time."""
        return [entry.plain() for entry in self._history.last(count)]

    def received(self):
        """Returns the messages from others in the order they arrived."""
        return [entry.plain() for entry in self._history.not_from(self.serial)]

    def reactions(self, serial, time):
        """Returns the reactions to a message as they are now, or None if it isn't kept."""
        entry = self._history.find(serial, time)
        return entry and entry.plain()["reactions"]

    def watch(self, serial):
        """Starts to read the signal that this person shares, instead of any other. "" only stops that.

        Returns the name of the signal, or "" if there is none.
        """
        source = self._server if serial == self.serial else self._room.peer(serial)
        watched = Watch(source) if source else None
        self._watched = watched if watched and watched.name else None
        return watched.name if watched else ""

    def read_watched(self):
        """Returns the last `value` and its `unit`, or {} if there is no new one. Once the signal is gone or turns out
        to be unreadable, this is what notices it, and the event follows."""
        watched = self._watched
        if watched is None:
            return {}
        value = watched.read()
        if watched.ended and self._watched is watched:
            self._watched = None
            self._emit("watching_stopped", serial=watched.serial, name=watched.owner, reason=watched.ended)
        return value

    def wait_for_events(self):
        """Blocks until there are events to read. Returns False once the chat is closed."""
        return not self._closed and self._happened.wait() and not self._closed

    def read_events(self):
        """Returns what has happened since the last call, in order. Only for one thread at a time."""
        self._happened.clear()
        return [self._events.popleft() for _ in range(len(self._events))]

    def _emit(self, event, **contents):
        self._events.append({"event": event, **contents})
        self._happened.set()
