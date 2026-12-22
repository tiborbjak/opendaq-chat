import unittest
from types import SimpleNamespace

from opendaq_chat.room import Room


class Unreadable:
    @property
    def manufacturer(self):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")


class FakeInstance:
    def __init__(self, *devices):
        self.available_devices = devices
        self.added = []

    def add_device(self, connection_string):
        self.added.append(connection_string)
        raise RuntimeError("unreachable")


def device(manufacturer, serial, connection_string):
    return SimpleNamespace(manufacturer=manufacturer, serial_number=serial, connection_string=connection_string)


class ScanTest(unittest.TestCase):
    def test_adds_only_new_peers_of_the_room(self):
        instance = FakeInstance(
            Unreadable(),
            device("HBK", "1", "vendor"),
            device("", "2", "no manufacturer"),
            device("opendaq-chat-other", "3", "longer"),
            device("opendaq", "4", "shorter"),
            device("OpenDAQ-Chat", "5", "case"),
            device("opendaq-chat", "mine", "myself"),
            device("opendaq-chat", "known", "known peer"),
            device("opendaq-chat", "", "no serial"),
            device("opendaq-chat", "6", "new peer"),
            device("opendaq-chat", "7", "another new peer"),
        )
        room = Room(instance, "opendaq-chat", "mine", None, None, discovery=True)
        room._peers["known"] = None
        with self.assertLogs("opendaq_chat"):
            room._scan()
        self.assertEqual(instance.added, ["new peer", "another new peer"])
