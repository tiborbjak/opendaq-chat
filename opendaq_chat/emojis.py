"""Finds emoji by their names. The data loads on first use, so it doesn't slow down the start."""
import re
import unicodedata
from functools import lru_cache
from importlib.util import find_spec

# If it is missing, the app must not start.
if find_spec("emoji") is None:
    raise ModuleNotFoundError("No module named 'emoji'", name="emoji")

# A name starts where a word could, which leaves out `14:30`, `http://` and `key:value`.
NAMES = re.compile(r"(?<![\w:])(?::[^\s:]+:)+")


@lru_cache(maxsize=None)
def named_emoji():
    """Returns (name, emoji) pairs. The aliases come first, as they are the names that other chats use."""
    from emoji import EMOJI_DATA, STATUS

    known = [(emoji, data) for emoji, data in EMOJI_DATA.items() if data["status"] == STATUS["fully_qualified"]]
    pairs = [(alias, emoji) for emoji, data in known for alias in data.get("alias", [])]
    pairs += [(data["en"], emoji) for emoji, data in known]
    return [(name.strip(":").lower(), emoji) for name, emoji in pairs]


@lru_cache(maxsize=None)
def emoji_by_name():
    return dict(reversed(named_emoji()))


def replace_names(text):
    """Returns the text with an emoji for each complete name like `:tada:`."""
    def replace(match):
        return emoji_by_name().get(match[1].lower(), match[0])
    return NAMES.sub(lambda names: re.sub(":([^:]+):", replace, names[0]), text)


def is_emoji(text):
    """Returns whether the text is exactly one known emoji."""
    from emoji import EMOJI_DATA

    return text in EMOJI_DATA


def padded(emoji):
    """Returns the emoji for use before a space, which emoji like ❤️ would cover: they are drawn two columns wide,
    but some terminals only advance by the one column of their first character."""
    drawn = [char for char in emoji if unicodedata.category(char) not in ("Mn", "Me", "Cf")]
    # One that this Python doesn't know yet is wide, as all new ones are.
    narrow = len(drawn) == 1 and unicodedata.east_asian_width(drawn[0]) not in "WF" and unicodedata.category(drawn[0]) != "Cn"
    return emoji + " " * narrow
