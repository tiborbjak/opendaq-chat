import json
import unittest
from datetime import datetime

from opendaq_chat.messages import Hears, clean, clean_name, decode, encode, encode_hears, parse_address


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
