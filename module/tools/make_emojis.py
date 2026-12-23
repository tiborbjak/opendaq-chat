"""Writes src/emojis.h from the table of the Python package `emoji`, so the module knows the same emoji as the app."""
from pathlib import Path

import emoji

HEADER = Path(__file__).resolve().parents[1] / "src/emojis.h"
PER_ROW = 20


def make():
    known = sorted(emoji.EMOJI_DATA, key=str.encode)
    rows = [" ".join(["", *known[i:i + PER_ROW], ""]) for i in range(0, len(known), PER_ROW)]
    lines = "\n".join(f'    "{row}",' for row in rows)
    return f"""// Made by tools/make_emojis.py from version {emoji.__version__} of the Python package `emoji`. Don't edit it.
#pragma once
#include "common.h"

#include <string_view>

BEGIN_NAMESPACE_CHAT_MODULE

// clang-format off
// All {len(known)} known emoji in the order of their bytes, each between spaces.
static constexpr std::string_view EmojiRows[] = {{
{lines}
}};
// clang-format on

END_NAMESPACE_CHAT_MODULE
"""


if __name__ == "__main__":
    HEADER.write_text(make(), encoding="utf-8", newline="\n")
