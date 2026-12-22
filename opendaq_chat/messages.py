"""Text on the wire and on the terminal. Everything a peer sends is untrusted."""
import json
import re
import time
import unicodedata
from datetime import datetime
from typing import NamedTuple

from .emojis import is_emoji

DEFAULT_PORT = 7420
MAX_MESSAGE_BYTES = 64 * 1024
MAX_NAME_LENGTH = 32
MAX_VERSION = 1_000_000
MAX_SERIAL_LENGTH = 64
MAX_CLOCK_DIFFERENCE = 24 * 60 * 60
MALFORMED = (ValueError, TypeError, KeyError, OverflowError, OSError, RecursionError)

# These reorder the text around them on the terminal.
BIDI_CONTROLS = set("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
UNSAFE_CATEGORIES = {"Cc", "Cs", "Zl", "Zp"}

ADDRESS = re.compile(r"(?P<host>\[[0-9a-fA-F:.]+(%[\w.-]+)?\]|[\w.-]+)(:(?P<port>\d{1,5}))?")


class Text(NamedTuple):
    time: datetime
    text: str


class Hears(NamedTuple):
    """The serial numbers of the peers that the sender receives messages from, and its version if it knows it.

    Those in `delivering` have to deliver them, as the sender isn't connected to them.
    """

    serials: list
    version: int | None = None
    delivering: list = []


class Reaction(NamedTuple):
    """An emoji for the message with this author's serial number and time, or one that is taken back."""

    emoji: str
    serial: str
    time: float
    removed: bool = False


class Delivery(NamedTuple):
    """What a peer passes to the `Deliver` function of another: one of its messages as sent, or its history."""

    serial: str
    name: str
    message: bytes | None = None
    history: str | None = None


def clean(text):
    """Returns the text on one line and without characters that could control the terminal."""
    text = re.sub(r"[\t\r\n]+", " ", text)
    return "".join("\ufffd" if unicodedata.category(c) in UNSAFE_CATEGORIES or c in BIDI_CONTROLS else c for c in text)


def clean_name(name):
    return clean(name)[:MAX_NAME_LENGTH].strip() or "anonymous"


def encode(text, time):
    return json.dumps({"time": time, "text": text}, ensure_ascii=False).encode("utf-8", "replace")


def fits(text):
    """Returns whether the text can be sent as one message."""
    return len(encode(text, 0)) <= MAX_MESSAGE_BYTES - 100


def encode_hears(serials, version=None, delivering=()):
    message = {"hears": serials}
    if delivering:
        message["delivering"] = delivering
    if version is not None:
        message["version"] = version
    return json.dumps(message).encode()


def encode_reaction(reaction):
    kind = "took_back" if reaction.removed else "reaction"
    return json.dumps({kind: reaction.emoji, "serial": reaction.serial, "time": reaction.time}).encode()


def add_number(data, number):
    """Returns the encoded message with a number, by which a receiver can tell when it gets the message twice."""
    return json.dumps({**json.loads(data), "number": number}, ensure_ascii=False).encode()


def read_number(data):
    """Returns the number in a valid message, or None if it has none."""
    number = json.loads(data).get("number")
    return number if type(number) is int else None


def encode_delivery(delivery):
    content = {"history": delivery.history} if delivery.message is None else {"message": delivery.message.decode()}
    return json.dumps({"serial": delivery.serial, "name": delivery.name, **content}, ensure_ascii=False)


def decode_delivery(data):
    """Returns a Delivery with a printable name. Raises ValueError if it is malformed."""
    try:
        fields = json.loads(data)
        serial, name, message, history = (fields.get(key) for key in ("serial", "name", "message", "history"))
        content = history if message is None else message
        if not is_serial(serial) or not isinstance(name, str) or not isinstance(content, str):
            raise ValueError
        return Delivery(serial, clean_name(name), None if message is None else message.encode(), history)
    except (*MALFORMED, AttributeError) as error:
        raise ValueError(f"malformed delivery: {type(error).__name__}") from None


def is_serial(serial):
    return isinstance(serial, str) and 0 < len(serial) <= MAX_SERIAL_LENGTH and clean(serial) == serial


def check_author(serial, sent):
    """Raises one of MALFORMED if no message can have this author's serial number and time."""
    if not is_serial(serial):
        raise ValueError("not a serial number")
    # A time far in the future would keep a message at the end of the history.
    if not 0 <= sent.timestamp() <= time.time() + MAX_CLOCK_DIFFERENCE:
        raise ValueError("not a plausible time")


def read_reaction(message, kind):
    """Returns the Reaction in parsed JSON. Raises one of MALFORMED if there is none."""
    emoji, serial, sent = message[kind], message["serial"], message["time"]
    # A bool is an int too.
    if not is_emoji(emoji) or type(sent) not in (int, float):
        raise ValueError
    sent = datetime.fromtimestamp(sent)
    check_author(serial, sent)
    return Reaction(emoji, serial, sent.timestamp(), kind == "took_back")


def read_text(message):
    """Returns the printable Text in parsed JSON. Raises one of MALFORMED if there is none."""
    text = message["text"]
    if not isinstance(text, str):
        raise TypeError
    return Text(datetime.fromtimestamp(message["time"]), clean(text))


def decode(data):
    """Returns a Text, whose text is printable, a Hears or a Reaction. Raises ValueError if the message is malformed."""
    if len(data) > MAX_MESSAGE_BYTES:
        raise ValueError("message too long")
    try:
        message = json.loads(data.decode())
        if "hears" in message:
            serials, delivering = message["hears"], message.get("delivering", [])
            for each in (serials, delivering):
                if not isinstance(each, list) or not all(isinstance(serial, str) for serial in each):
                    raise TypeError
            version = message.get("version")
            # A bool is an int too.
            if version is not None and (type(version) is not int or not 0 < version <= MAX_VERSION):
                raise ValueError
            return Hears(serials, version, delivering)
        for kind in ("reaction", "took_back"):
            if kind in message:
                return read_reaction(message, kind)
        return read_text(message)
    except MALFORMED as error:
        raise ValueError(f"malformed message: {type(error).__name__}") from None


def parse_address(address):
    """Returns `host:port` for `host[:port]`, where an IPv6 host is in brackets. Raises ValueError."""
    match = ADDRESS.fullmatch(address)
    port = int(match["port"] or DEFAULT_PORT) if match else 0
    if not 0 < port < 65536:
        raise ValueError(f"not a valid address: {address}")
    return f"{match['host']}:{port}"
