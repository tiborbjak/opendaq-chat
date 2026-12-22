"""Finds emoji by their names. The data loads on first use, so it doesn't slow down the start."""
import re
from functools import lru_cache
from importlib.util import find_spec

from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.document import Document
from prompt_toolkit.utils import get_cwidth

# If it is missing, the app must not start.
if find_spec("emoji") is None:
    raise ModuleNotFoundError("No module named 'emoji'", name="emoji")

MAX_FOUND = 10

# A name starts where a word could, which leaves out `14:30`, `http://` and `key:value`.
NAMES = re.compile(r"(?<![\w:])(?::[^\s:]+:)+")
UNFINISHED = re.compile(r"(?<![\w:]):([a-z]{2}[^\s:]*)$")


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


def search(text):
    """Returns (emoji, name) pairs for the names that contain the text, the best first."""
    names = [pair for pair in named_emoji() if text in pair[0] and "skin_tone" not in pair[0]]
    names.sort(key=lambda pair: (not pair[0].startswith(text), f"_{text}" not in f"_{pair[0]}", len(pair[0])))
    found = {}
    for name, emoji in names:
        found.setdefault(emoji, name)
    return list(found.items())[:MAX_FOUND]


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
    return emoji + " " * (sum(map(get_cwidth, emoji)) == 1)


class EmojiCompleter(Completer):
    def get_completions(self, document: Document, complete_event):
        if match := UNFINISHED.search(document.text_before_cursor):
            for emoji, name in search(match[1]):
                # Terminals disagree on the width of emoji made of several, which would garble the list.
                simple = emoji.split("\u200d")[0].replace("\ufe0f", "")
                yield Completion(emoji, -len(match[0]), f"{padded(simple)} {name}")
