import json
import time
import unittest
from datetime import datetime

from opendaq_chat.history import MAX_BYTES, MAX_ENTRIES, MAX_SHOWN, History, describe_reaction
from opendaq_chat.messages import MAX_CLOCK_DIFFERENCE

NOW = time.time()


def message(n, text=None, serial="a"):
    """The n-th message, one second after the one before."""
    return serial, f"name of {serial}", datetime.fromtimestamp(NOW - 1000 + n), text or f"text {n}"


def history(*messages):
    result = History()
    for each in messages:
        result.add(*each)
    return result


def texts(entries):
    return [entry.text for entry in entries]


class HistoryTest(unittest.TestCase):
    def test_merges_in_time_order_without_duplicates(self):
        mine = history(message(2), message(5, serial="b"))
        self.assertEqual(texts(mine.merge(history(message(3), message(1), message(2)).dump())), ["text 1", "text 3"])
        self.assertEqual(texts(mine.merge(history(message(4), message(3)).dump())), ["text 4"])
        self.assertEqual(texts(mine.last(20)), [f"text {n}" for n in range(1, 6)])
        self.assertEqual(texts(mine.last(2)), ["text 4", "text 5"])
        self.assertEqual(mine.last(1)[0].name, "name of b")

    def test_same_text_from_another_author_or_time_is_not_a_duplicate(self):
        mine = history(message(1, "hi"))
        self.assertEqual(len(mine.merge(history(message(1, "hi", "b"), message(2, "hi")).dump())), 2)

    def test_live_message_during_a_merge_shows_once(self):
        peer = history(message(1), message(2)).dump()
        mine = History()
        self.assertTrue(mine.add(*message(1)))
        self.assertEqual(texts(mine.merge(peer)), ["text 2"])
        self.assertFalse(mine.add(*message(2)))
        self.assertEqual(texts(mine.last(20)), ["text 1", "text 2"])

    def test_live_message_that_a_merge_did_not_show_is_shown(self):
        mine = History()
        self.assertEqual(len(mine.merge(history(*map(message, range(MAX_SHOWN + 5))).dump())), MAX_SHOWN)
        self.assertEqual(len(mine.last(MAX_ENTRIES)), MAX_SHOWN + 5)
        self.assertTrue(mine.add(*message(4)))
        self.assertFalse(mine.add(*message(5)))

    def test_reaction_quotes_my_own_copy(self):
        mine = history(message(1, "hi"), message(2, "x" * 41, "b"))
        for (serial, _, sent, _), quoted in ((message(1), 'name of a: "hi"'),
                                             (message(2, serial="b"), f'name of b: "{"x" * 39}…"'),
                                             (message(1, serial="b"), "an earlier message")):
            entry = mine.find(serial, sent.timestamp())
            self.assertEqual(describe_reaction("cyn", "👍", entry), f"cyn reacted 👍 to {quoted}")

    def test_only_the_newest_are_kept(self):
        mine = history(*map(message, range(10, MAX_ENTRIES + 10)))
        self.assertEqual(mine.merge(history(message(1)).dump()), [])
        mine.add(*message(500))
        kept = texts(mine.last(1000))
        self.assertEqual((len(kept), kept[0], kept[-1]), (MAX_ENTRIES, "text 11", "text 500"))

    def test_dump_drops_the_oldest_to_fit(self):
        # Each of these takes up 60000 bytes, but only 20000 characters.
        dump = history(*(message(n, "€" * 20000 + str(n)) for n in range(8))).dump()
        self.assertLessEqual(len(dump.encode()), MAX_BYTES)
        self.assertEqual([text[-1] for text in texts(History().merge(dump))], ["4", "5", "6", "7"])

        normal = history(*(message(n, "x" * 1000) for n in range(MAX_ENTRIES))).dump()
        self.assertEqual(len(json.loads(normal)), MAX_ENTRIES)

    def test_malformed_history_is_rejected(self):
        for data in ("", "{}", "5", "[", "[" * 100000, "[" + " " * MAX_BYTES + "]"):
            with self.subTest(data=data[:10]), self.assertRaises(ValueError):
                History().merge(data)

    def test_bad_entries_are_skipped(self):
        good = {"serial": "a", "name": "ana", "time": NOW, "text": "good"}
        changes = [{"serial": 5}, {"serial": ""}, {"serial": "x" * 65}, {"serial": "\ud800"}, {"name": None},
                   {"text": 5}, {"text": "x" * 70000}, {"time": "now"}, {"time": None}, {"time": float("nan")}, {"time": 1e400},
                   {"time": -1}, {"time": NOW + MAX_CLOCK_DIFFERENCE + 3600}]
        missing = [{key: good[key] for key in good if key != left_out} for left_out in good]
        for bad in (5, None, "text", [], {}, *missing, *({**good, **change} for change in changes)):
            with self.subTest(bad=str(bad)[:80]):
                self.assertEqual(texts(History().merge(json.dumps([bad, good]))), ["good"])

    def test_number_of_entries_is_capped(self):
        many = [{"serial": "a", "name": "", "time": n, "text": ""} for n in range(MAX_ENTRIES * 2)]
        mine = History()
        mine.merge(json.dumps(many))
        self.assertEqual(len(mine.last(1000)), MAX_ENTRIES)

    def test_names_and_texts_are_cleaned(self):
        entry = {"serial": "a", "name": "\x1b" + "x" * 100, "time": NOW, "text": "a\nb\u202e\ud800"}
        shown = History().merge(json.dumps([entry]))[0]
        self.assertEqual((shown.name, shown.text), ("\ufffd" + "x" * 31, "a b\ufffd\ufffd"))

    def test_live_message_with_an_absurd_time_is_shown_but_not_kept(self):
        mine = History()
        self.assertTrue(mine.add("a", "ana", datetime.fromtimestamp(NOW + 10 * MAX_CLOCK_DIFFERENCE), "future"))
        self.assertEqual(mine.last(20), [])
