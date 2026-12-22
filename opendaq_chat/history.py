"""The last messages of the room. What other peers return of it is untrusted."""
import json
import threading
import time
from typing import NamedTuple

from .messages import MALFORMED, MAX_MESSAGE_BYTES, clean, clean_name, read_text

MAX_ENTRIES = 200
MAX_BYTES = 256 * 1024
MAX_SERIAL_LENGTH = 64
MAX_CLOCK_DIFFERENCE = 24 * 60 * 60
MAX_SHOWN = 20


class Entry(NamedTuple):
    serial: str
    name: str
    time: float
    text: str

    @property
    def key(self):
        return self.serial, self.time, self.text


def make_entry(serial, name, sent, text):
    """Raises one of MALFORMED if the message can't be in the history."""
    if not 0 < len(serial) <= MAX_SERIAL_LENGTH or clean(serial) != serial:
        raise ValueError("not a serial number")
    if len(text) > MAX_MESSAGE_BYTES:
        raise ValueError("text too long")
    # A time far in the future would keep the entry at the end.
    if not 0 <= sent.timestamp() <= time.time() + MAX_CLOCK_DIFFERENCE:
        raise ValueError("not a plausible time")
    return Entry(serial, clean_name(name), sent.timestamp(), text)


def parse(data):
    """Returns the valid entries by their key. Raises ValueError if the data isn't a list."""
    if len(data) > MAX_BYTES:
        raise ValueError("history too long")
    try:
        items = json.loads(data)
    except RecursionError:
        raise ValueError("history nested too deeply") from None
    if not isinstance(items, list):
        raise ValueError("history is not a list")
    entries = {}
    for item in items[-MAX_ENTRIES:]:
        try:
            entry = make_entry(item["serial"], item["name"], *read_text(item))
        except MALFORMED:
            continue
        entries[entry.key] = entry
    return entries


class History:
    """Can be used from any thread."""

    def __init__(self):
        self._lock = threading.Lock()
        self._entries = {}
        self._shown_by_merge = set()

    def add(self, serial, name, sent, text):
        """Keeps a message that was just sent or received. Returns False if a merge has already shown it."""
        try:
            entry = make_entry(serial, name, sent, text)
        except MALFORMED:
            return True
        with self._lock:
            self._insert({entry.key: entry})
            return entry not in self._shown_by_merge

    def merge(self, data):
        """Adds what a peer returned. Returns the newest of the messages that weren't known, in time order."""
        entries = parse(data)
        with self._lock:
            new = {key: entry for key, entry in entries.items() if key not in self._entries}
            self._insert(new)
            shown = [entry for key, entry in self._entries.items() if key in new][-MAX_SHOWN:]
            self._shown_by_merge.intersection_update(self._entries.values())
            self._shown_by_merge.update(shown)
        return shown

    def _insert(self, entries):
        newest = sorted({**self._entries, **entries}.values(), key=lambda entry: entry.time)[-MAX_ENTRIES:]
        self._entries = {entry.key: entry for entry in newest}

    def last(self, count):
        with self._lock:
            return list(self._entries.values())[-count:]

    def dump(self):
        """Returns the newest entries that fit into MAX_BYTES, as JSON."""
        items = []
        size = 0
        for entry in reversed(self.last(MAX_ENTRIES)):
            item = json.dumps(entry._asdict(), ensure_ascii=False)
            size += len(item.encode()) + 2
            if size > MAX_BYTES:
                break
            items.append(item)
        return f"[{', '.join(reversed(items))}]"
