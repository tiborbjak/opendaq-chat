"""Text as people see it, for the core and the frontend."""
import re
import unicodedata
from datetime import date, datetime

from .emojis import padded

MAX_NAME_LENGTH = 32

# These reorder the text around them on the terminal.
BIDI_CONTROLS = set("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
UNSAFE_CATEGORIES = {"Cc", "Cs", "Zl", "Zp"}


def clean(text):
    """Returns the text on one line and without characters that could control the terminal."""
    text = re.sub(r"[\t\r\n]+", " ", text)
    return "".join("\ufffd" if unicodedata.category(c) in UNSAFE_CATEGORIES or c in BIDI_CONTROLS else c for c in text)


def clean_name(name):
    return clean(name)[:MAX_NAME_LENGTH].strip() or "anonymous"


def shorten(text, length):
    return text if len(text) <= length else text[:length - 1] + "…"


def past_text(entry, name):
    """Returns an earlier message as shown, with this for its author and without the reactions."""
    time = datetime.fromtimestamp(entry.time)
    day = "" if time.date() == date.today() else f"{time:%Y-%m-%d} "
    return f"[{day}{time:%H:%M}] {name}: {entry.text}"


def reaction_counts(reactions):
    """Returns the reactions as shown after the message."""
    return "".join(f"  {padded(emoji)} {count}" for emoji, count in reactions.items())
