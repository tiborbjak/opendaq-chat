"""Writes src/emojis.h from the table of the Python package `emoji`, so the module knows the same emoji as the app."""
import sys
from pathlib import Path

import emoji

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from opendaq_chat.emojis import padded  # noqa: E402

HEADER = ROOT / "module/src/emojis.h"
PER_ROW = 20


def rows(emojis, end=""):
    texts = [" ".join(["", *emojis[i:i + PER_ROW], ""]) for i in range(0, len(emojis), PER_ROW)]
    return "\n".join(f'    "{text}"{end}' for text in texts)


def make():
    known = sorted(emoji.EMOJI_DATA, key=str.encode)
    narrow = [each for each in known if padded(each) != each]
    return f"""// Made by tools/make_emojis.py from version {emoji.__version__} of the Python package `emoji`. Don't edit it.
#pragma once
#include "common.h"

#include <string_view>

BEGIN_NAMESPACE_CHAT_MODULE

// clang-format off
// All {len(known)} known emoji in the order of their bytes, each between spaces.
static constexpr std::string_view EmojiRows[] = {{
{rows(known, ",")}
}};

// Those that some terminals draw over the space that follows, so it takes two.
static constexpr std::string_view NarrowEmoji =
{rows(narrow)};
// clang-format on

END_NAMESPACE_CHAT_MODULE
"""


if __name__ == "__main__":
    HEADER.write_text(make(), encoding="utf-8", newline="\n")
