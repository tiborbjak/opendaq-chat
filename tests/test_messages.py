import json
import time
import unittest
from datetime import datetime

from opendaq_chat.core.messages import (MAX_CLOCK_DIFFERENCE, Delivery, Hears, Reaction, add_number, decode,
                                        decode_delivery, encode, encode_delivery, encode_hears, encode_reaction,
                                        parse_address, read_number)
from opendaq_chat.text import clean, clean_name


class MessagesTest(unittest.TestCase):
    def test_round_trip(self):
        self.assertEqual(decode(encode("žluťoučký 👩‍👩‍👧", 0)), (datetime.fromtimestamp(0), "žluťoučký 👩‍👩‍👧"))

        self.assertEqual(decode(encode_hears(["a", "b"])), Hears(["a", "b"]))
        self.assertNotIn(b"version", encode_hears(["a"]))
        self.assertEqual(decode(encode_hears(["a"], 12)), Hears(["a"], 12))

    def test_malformed_messages_are_rejected(self):
        cases = [b"", b"\xff\xfe", b"[1]", b'"text"', b"{}", b"[" * 60000, b'{"time": 0, "text": 5}',
                 b'{"time": "now", "text": ""}', b'{"time": 1e400, "text": ""}', b'{"time": NaN, "text": ""}',
                 b'{"time": 1%s, "text": ""}' % (b"0" * 400), encode("x" * 70000, 0),
                 b'"hears"', b'{"hears": 5}', b'{"hears": "abc"}', b'{"hears": {"a": 1}}', b'{"hears": ["a", 1]}',
                 *(b'{"hears": [], "version": %s}' % version
                   for version in (b"true", b"0", b"-1", b"1e3", b'"5"', b"1000001"))]
        for data in cases:
            with self.subTest(data=data[:40]), self.assertRaises(ValueError):
                decode(data)

    def test_reaction_round_trip(self):
        for emoji in ("👍", "👍🏽", "❤️", "👩‍👩‍👧", "🏴󠁧󠁢󠁥󠁮󠁧󠁿"):
            reaction = Reaction(emoji, "a" * 32, datetime.now().timestamp())
            self.assertEqual(decode(encode_reaction(reaction)), reaction)
            removal = reaction._replace(removed=True)
            self.assertEqual(decode(encode_reaction(removal)), removal)
            # Older versions would show it as a new one.
            self.assertNotIn(b'"reaction"', encode_reaction(removal))

    def test_malformed_reactions_are_rejected(self):
        good = {"reaction": "👍", "serial": "a", "time": 1}
        changes = [*({"reaction": bad} for bad in ("", "👍👍", "👍 ", "👍\x1b[2J", "a", ":tada:", "\u200d", 5, None, ["👍"], {})),
                   *({"serial": bad} for bad in ("", "x" * 65, "\x1b", 5, None, ["a"], {"a": 1})),
                   *({"time": bad} for bad in ("1", None, True, -1, float("nan"), 1e400, 10 ** 400, [1],
                                               time.time() + MAX_CLOCK_DIFFERENCE + 60))]
        missing = [{key: good[key] for key in good if key != left_out} for left_out in ("serial", "time")]
        self.assertEqual(decode(json.dumps(good).encode()), Reaction("👍", "a", 1))
        for bad in (*missing, *({**good, **change} for change in changes)):
            for kind in ("reaction", "took_back"):
                data = json.dumps(bad).replace('"reaction"', f'"{kind}"').encode()
                with self.subTest(data=data[:80]), self.assertRaises(ValueError):
                    decode(data)

    def test_delivery_round_trip(self):
        for delivery in (Delivery("a", "ana žluť", encode("🎉", 0)), Delivery("a", "ana", history="[]")):
            self.assertEqual(decode_delivery(encode_delivery(delivery)), delivery)

    def test_malformed_deliveries_are_rejected(self):
        good = {"serial": "a", "name": "\x1b", "message": "{}"}
        self.assertEqual(decode_delivery(json.dumps(good)), Delivery("a", "\ufffd", b"{}"))
        changes = ({"serial": "\x1b"}, {"serial": None}, {"name": 5}, {"message": 5}, {"message": None}, {"message": "\ud800"})
        for data in ("", "[" * 100000, "[]", *(json.dumps({**good, **change}) for change in changes)):
            with self.subTest(data=data[:80]), self.assertRaises(ValueError):
                decode_delivery(data)

    def test_numbers(self):
        numbered = add_number(encode("x", 0), 7)
        self.assertEqual(decode(numbered), decode(encode("x", 0)))
        self.assertEqual([read_number(data) for data in (numbered, b"{}", b'{"number": []}')], [7, None, None])

    def test_control_characters_are_replaced(self):
        self.assertEqual(clean("a\x1b[2J\x07\x9b\u202e\u2028b\nc\td"), "a\ufffd[2J\ufffd\ufffd\ufffd\ufffdb c d")
        lone_surrogate = json.dumps({"time": 0, "text": "\ud800"}).encode()
        self.assertEqual(decode(lone_surrogate)[1], "\ufffd")

    def test_name_is_never_empty_or_long(self):
        self.assertEqual(clean_name(" \n"), "anonymous")
        self.assertEqual(clean_name("x" * 100), "x" * 32)

    def test_parse_address(self):
        for address, expected in {"host": "host:7420", "10.0.0.1:80": "10.0.0.1:80", "[::1]": "[::1]:7420",
                                  "[fe80::1%eth0]:7431": "[fe80::1%eth0]:7431"}.items():
            self.assertEqual(parse_address(address), expected)
        for address in ("", ":7420", "host:", "host:0", "host:65536", "::1", "host/path", "a b"):
            with self.subTest(address=address), self.assertRaises(ValueError):
                parse_address(address)
