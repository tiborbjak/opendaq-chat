"""Shows what the core reports."""
import logging
import threading
from datetime import datetime
from typing import NamedTuple

from .emojis import padded
from .text import reaction_counts, shorten

log = logging.getLogger("opendaq_chat")

MAX_QUOTED = 40
ALONE = "nobody has joined yet, so this may not have reached anyone"
NOTICES = {
    "joined": "{name} joined",
    "left": "{name} left",
    "sharing_started": "{name} is sharing {signal}, type /plot {name} to see it",
    "sharing_stopped": "{name} stopped sharing {signal}",
    "newer_version": "{name} has a newer version, type /update to get it",
    "peer_unreachable": "found a peer at {host} but can't connect, a firewall there may be blocking port {port}; "
                        "they can /update and /connect to you instead",
    # The results of `connect`. There is nothing to say if it simply worked.
    "connected_one_way": "connected to {name}, who can't hear you until they connect to you",
    "already_connected": "{address}: already connected",
    "myself": "{address}: that's you",
    "not_a_peer": "{address}: not a chat peer",
    "failed": "could not connect to {address}",
}

_showing = threading.Lock()


class Message(NamedTuple):
    serial: str
    name: str
    time: float
    text: str
    reactions: dict = {}

    @property
    def key(self):
        return self.serial, self.time, self.text

    @property
    def counts(self):
        return reaction_counts(self.reactions)


def describe_reaction(name, emoji, removed, message):
    """Returns what to show for a reaction to the message, which is None if it isn't known here."""
    emoji = padded(emoji)
    done = f"{name} took back {emoji} from" if removed else f"{name} reacted {emoji} to"
    if message is None:
        return f"{done} an earlier message"
    return f'{done} {message.name}: "{shorten(message.text, MAX_QUOTED)}"{message.counts}'


def show(app, event):
    screen = app.screen
    match event:
        case {"event": "message", "message": message, "own": own}:
            message = Message(**message)
            write = screen.own_message if own else screen.message
            write(datetime.fromtimestamp(message.time), message.name, message.text, message.key)
        case {"event": "reaction", "name": name, "emoji": emoji, "removed": removed, "message": message, "own": own}:
            message = Message(**message) if message else None
            screen.reaction(describe_reaction(name, emoji, removed, message), message, rings=not own and not removed)
        case {"event": "history_merged", "messages": messages}:
            screen.history([Message(**message) for message in messages])
        case {"event": "watching_stopped", "name": name, "reason": reason}:
            app.plot.stop()
            screen.notice(f"can't plot {name}'s signal: the samples aren't plain numbers"
                          if reason == "not_plain_numbers" else f"the plot of {name}'s signal has ended")
        case _:
            if notice := NOTICES.get(event.get("result", event["event"])):
                screen.notice(notice.format(**event))
    if event.get("alone"):
        screen.notice(ALONE)


def show_events(app):
    """Shows what has happened. Waits for another thread that does, so what the caller shows next comes after it."""
    with _showing:
        for event in app.chat.read_events():
            try:
                show(app, event)
            except Exception:
                log.exception("could not show %s", event["event"])


def follow(app):
    """Shows what happens until the chat is closed."""
    while app.chat.wait_for_events():
        show_events(app)
