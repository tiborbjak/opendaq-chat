"""The last messages of the room. What other peers return of it is untrusted."""
import json
import threading
from dataclasses import dataclass, field, replace

from .emojis import is_emoji, padded
from .messages import MALFORMED, MAX_MESSAGE_BYTES, check_author, clean_name, is_serial, read_text

MAX_ENTRIES = 200
MAX_BYTES = 256 * 1024
MAX_SHOWN = 20
MAX_QUOTED = 40
MAX_EMOJI = 20
MAX_REACTORS = 50


@dataclass(frozen=True)
class Entry:
    serial: str
    name: str
    time: float
    text: str
    # The serial numbers of those who reacted, by emoji. Never changed in place, as other threads may be reading it.
    reactions: dict = field(default_factory=dict, compare=False)

    @property
    def key(self):
        return self.serial, self.time, self.text

    @property
    def counts(self):
        """The reactions as shown after the message."""
        return "".join(f"  {padded(emoji)} {len(serials)}" for emoji, serials in self.reactions.items())


def shorten(text, length):
    return text if len(text) <= length else text[:length - 1] + "…"


def message_key(serial, sent, text):
    """Returns the key of the entry for this message, or None if its time is so absurd that it can't have one."""
    try:
        return serial, sent.timestamp(), text
    except MALFORMED:
        return None


def make_entry(serial, name, sent, text):
    """Raises one of MALFORMED if the message can't be in the history."""
    check_author(serial, sent)
    if len(text) > MAX_MESSAGE_BYTES:
        raise ValueError("text too long")
    return Entry(serial, clean_name(name), sent.timestamp(), text)


def read_reactions(reactions):
    """Returns the valid ones of the reactions that a peer returned with an entry."""
    if not isinstance(reactions, dict):
        return {}
    return join_reactions({}, {emoji: filter(is_serial, serials) for emoji, serials in reactions.items()
                               if is_emoji(emoji) and isinstance(serials, list)})


def join_reactions(reactions, more):
    """Returns both together, as far as the limits allow."""
    joined = dict(reactions)
    for emoji, serials in more.items():
        serials = tuple(dict.fromkeys([*joined.get(emoji, ()), *serials]))[:MAX_REACTORS]
        if serials and (emoji in joined or len(joined) < MAX_EMOJI):
            joined[emoji] = serials
    return joined


def describe_reaction(name, reaction, entry):
    """Returns what to show for a reaction to the entry, which is None if it isn't known here."""
    emoji = padded(reaction.emoji)
    done = f"{name} took back {emoji} from" if reaction.removed else f"{name} reacted {emoji} to"
    if entry is None:
        return f"{done} an earlier message"
    return f'{done} {entry.name}: "{shorten(entry.text, MAX_QUOTED)}"{entry.counts}'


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
        entries[entry.key] = replace(entry, reactions=read_reactions(item.get("reactions")))
    return entries


class History:
    """Can be used from any thread."""

    def __init__(self):
        self._lock = threading.Lock()
        self._entries = {}
        # The keys of those that weren't fetched, in the order they arrived.
        self._live = {}
        self._shown_by_merge = set()
        # Set on every change, for whoever shows the messages.
        self.changed = threading.Event()

    def add(self, serial, name, sent, text):
        """Keeps a message that was just sent or received. Returns False if a merge has already shown it."""
        try:
            entry = make_entry(serial, name, sent, text)
        except MALFORMED:
            return True
        with self._lock:
            if entry.key in self._entries:
                entry = replace(entry, reactions=self._entries[entry.key].reactions)
            self._live[entry.key] = None
            self._insert({entry.key: entry})
            return entry not in self._shown_by_merge

    def merge(self, data):
        """Adds what a peer returned. Returns the newest of the messages that weren't known, in time order."""
        entries = parse(data)
        with self._lock:
            new = entries.keys() - self._entries.keys()
            for key in entries.keys() - new:
                mine = self._entries[key]
                entries[key] = replace(mine, reactions=join_reactions(mine.reactions, entries[key].reactions))
            self._insert(entries)
            shown = [entry for key, entry in self._entries.items() if key in new][-MAX_SHOWN:]
            self._shown_by_merge.intersection_update(self._entries.values())
            self._shown_by_merge.update(shown)
        return shown

    def _insert(self, entries):
        newest = sorted({**self._entries, **entries}.values(), key=lambda entry: entry.time)[-MAX_ENTRIES:]
        self._entries = {entry.key: entry for entry in newest}
        self._live = {key: None for key in self._live if key in self._entries}
        self.changed.set()

    def last(self, count):
        with self._lock:
            return list(self._entries.values())[-count:]

    def counts(self, key, default=""):
        """Returns the reactions to the message with this key as they are now, or the default if it isn't here."""
        with self._lock:
            return self._entries[key].counts if key in self._entries else default

    def not_from(self, serial):
        """Returns those that were fetched by time, and then the live ones as they arrived, whatever their clocks say."""
        with self._lock:
            fetched = [entry for key, entry in self._entries.items() if key not in self._live]
            live = [self._entries[key] for key in self._live]
        return [entry for entry in fetched + live if entry.serial != serial]

    def react(self, serial, reaction):
        """Adds or removes the reaction of the peer with this serial number.

        Returns the message as it is now, or None if it isn't here, and whether its reactions have changed.
        """
        with self._lock:
            entry = next((entry for entry in self._entries.values()
                          if (entry.serial, entry.time) == (reaction.serial, reaction.time)), None)
            if entry is None:
                return None, False
            if reaction.removed:
                left = {emoji: tuple(each for each in serials if (emoji, each) != (reaction.emoji, serial))
                        for emoji, serials in entry.reactions.items()}
                reactions = {emoji: serials for emoji, serials in left.items() if serials}
            else:
                reactions = join_reactions(entry.reactions, {reaction.emoji: [serial]})
            changed = reactions != entry.reactions
            entry = self._entries[entry.key] = replace(entry, reactions=reactions)
            self.changed.set()
            return entry, changed

    def dump(self):
        """Returns the newest entries that fit into MAX_BYTES, as JSON, and as many of their reactions as still fit."""
        items = []
        size = 0
        entries = self.last(MAX_ENTRIES)[::-1]
        for entry in entries:
            item = json.dumps({key: value for key, value in vars(entry).items() if key != "reactions"},
                              ensure_ascii=False)
            size += len(item.encode()) + 2
            if size > MAX_BYTES:
                break
            items.append(item)
        for i, entry in enumerate(entries[:len(items)]):
            with_reactions = json.dumps(vars(entry), ensure_ascii=False)
            added = len(with_reactions.encode()) - len(items[i].encode())
            if entry.reactions and size + added <= MAX_BYTES:
                items[i] = with_reactions
                size += added
        return f"[{', '.join(reversed(items))}]"
