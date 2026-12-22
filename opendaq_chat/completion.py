"""Offers emoji while their names are typed."""
import re

from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.document import Document

from .emojis import named_emoji, padded

MAX_FOUND = 10
UNFINISHED = re.compile(r"(?<![\w:]):([a-z]{2}[^\s:]*)$")


def search(text):
    """Returns (emoji, name) pairs for the names that contain the text, the best first."""
    names = [pair for pair in named_emoji() if text in pair[0] and "skin_tone" not in pair[0]]
    names.sort(key=lambda pair: (not pair[0].startswith(text), f"_{text}" not in f"_{pair[0]}", len(pair[0])))
    found = {}
    for name, emoji in names:
        found.setdefault(emoji, name)
    return list(found.items())[:MAX_FOUND]


class EmojiCompleter(Completer):
    def get_completions(self, document: Document, complete_event):
        if match := UNFINISHED.search(document.text_before_cursor):
            for emoji, name in search(match[1]):
                # Terminals disagree on the width of emoji made of several, which would garble the list.
                simple = emoji.split("\u200d")[0].replace("\ufe0f", "")
                yield Completion(emoji, -len(match[0]), f"{padded(simple)} {name}")
