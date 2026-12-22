import subprocess
import sys
import unittest

from prompt_toolkit.document import Document

from opendaq_chat.completion import MAX_FOUND, EmojiCompleter, search
from opendaq_chat.emojis import padded, replace_names


class EmojisTest(unittest.TestCase):
    def test_finds_by_any_part_of_a_name_or_alias(self):
        for text in ("bic", "biceps", "muscle"):
            self.assertIn("💪", dict(search(text)), text)
        self.assertEqual(search("tada"), [("🎉", "tada")])
        self.assertEqual(search("nosuchthing"), [])

    def test_exact_names_come_first_then_prefixes_then_words(self):
        self.assertEqual(search("heart")[0], ("❤️", "heart"))
        names = [name for _, name in search("bic")]
        self.assertEqual(names[:2], ["bicycle", "bicyclist"])
        self.assertLess(names.index("flexed_biceps"), names.index("alembic"))
        self.assertEqual([emoji for emoji, _ in search("turkey")], ["🇹🇷", "🦃"])

    def test_is_short_and_without_skin_tones_or_duplicates(self):
        self.assertEqual(len(search("face")), MAX_FOUND)
        for text in ("thumb", "skin", "tone", "wav"):
            found = search(text)
            self.assertFalse([emoji for emoji, _ in found if set(emoji) & set("🏻🏼🏽🏾🏿")], text)
            self.assertEqual(len(dict(found)), len(found))

    def test_replaces_complete_names(self):
        for text, expected in {
            "well done :tada:": "well done 🎉", ":muscle::Tada:!": "💪🎉!", "(:+1:)": "(👍)",
            ":thumbs_up_medium_skin_tone:": "👍🏽", ":nosuchthing: :tada": ":nosuchthing: :tada",
            ":nosuchthing::tada:": ":nosuchthing:🎉",
        }.items():
            self.assertEqual(replace_names(text), expected)

    def test_leaves_ordinary_colons_alone(self):
        for text in ("14:30", "1:100:2", "http://a:b:c", "fe80::100:1", ":) :D ::", "key:tada:x", "at :30"):
            self.assertEqual(replace_names(text), text)
            for end in range(len(text) + 1):
                self.assertEqual(list(EmojiCompleter().get_completions(Document(text[:end]), None)), [], text[:end])

    def test_space_after_an_emoji_wider_than_its_first_character(self):
        self.assertEqual([padded(emoji) for emoji in ("❤️", "1️⃣", "👍", "🇹🇷")], ["❤️ ", "1️⃣ ", "👍", "🇹🇷"])

    def test_data_is_not_loaded_at_the_start(self):
        code = "import sys, opendaq_chat.cli; sys.exit('emoji' in sys.modules)"
        self.assertEqual(subprocess.run([sys.executable, "-c", code], timeout=60).returncode, 0)
