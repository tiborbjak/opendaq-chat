import threading
import unittest
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock, patch

from opendaq_chat.core.messages import Hears
from opendaq_chat.core.room import Peer, Room
from opendaq_chat.events import show


def show_in(notices):
    """Returns what a room needs to have its events shown in this list."""
    app = SimpleNamespace(screen=SimpleNamespace(notice=notices.append))
    return lambda event, **contents: show(app, {"event": event, **contents})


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


def device(manufacturer, serial, connection_string, address="10.0.0.1", port=7420):
    capability = SimpleNamespace(protocol_id="OpenDAQNativeConfiguration", port=port,
                                 address_info=[SimpleNamespace(address=address)])
    return SimpleNamespace(manufacturer=manufacturer, serial_number=serial, connection_string=connection_string,
                           server_capabilities=[capability])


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
        room = Room(instance, "opendaq-chat", "mine", None, None, discovery=True, history=None)
        room._peers["known"] = SimpleNamespace(connection=object())
        with self.assertLogs("opendaq_chat"):
            room._scan()
        self.assertEqual(instance.added, ["new peer", "another new peer"])


class SharingTest(unittest.TestCase):
    def test_sharing_is_noticed_once_with_a_clean_name(self):
        notices = []
        room = Room(None, "opendaq-chat", "mine", show_in(notices), None, True, None)
        signal = SimpleNamespace(name="\x1b[2JAI0")
        peer = SimpleNamespace(serial="1", name="ana", shares=None, shared_signal=lambda: signal)
        for signal in (signal, signal, None, None):
            room._check_shares(peer)
        self.assertEqual(notices, ["ana is sharing \ufffd[2JAI0, type /plot ana to see it",
                                   "ana stopped sharing \ufffd[2JAI0"])


    def test_a_device_removed_while_looking_does_not_drop_the_peer(self):
        notices = []
        room = Room(None, "opendaq-chat", "mine", show_in(notices), None, True, None)
        peer = Peer("1", "ana")
        peer.shares = "AI0"
        peer.connection = SimpleNamespace(connected=lambda: True, receive=lambda: [])
        peer.shared_signal = Mock(side_effect=[RuntimeError, None])
        peer.hears_me.set()
        with self.assertLogs("opendaq_chat"):
            room._poll_peer(peer)
        self.assertEqual(notices, [])
        room._poll_peer(peer)
        self.assertEqual(notices, ["ana stopped sharing AI0"])


class UnreachableTest(unittest.TestCase):
    def setUp(self):
        self.notices = []
        self.instance = FakeInstance()
        self.room = Room(self.instance, "opendaq-chat", "mine", show_in(self.notices), None,
                         discovery=True, history=None)

    def scan(self, times, *devices):
        self.instance.available_devices = devices
        for _ in range(times):
            self.room._scan()

    def test_not_noticed_right_away(self):
        with self.assertLogs("opendaq_chat"):
            self.scan(5, device("opendaq-chat", "1", "peer"))
        self.assertEqual(self.notices, [])

    def test_a_peer_that_delivers_is_not_noticed_and_tried_rarely(self):
        self.room._peers["1"] = Peer("1", "ana")
        with patch("opendaq_chat.core.room.TIME_BEFORE_NOTICE", 0):
            self.scan(5, device("opendaq-chat", "1", "peer"))
            self.room._peers["1"].connect_at = 0
            self.scan(5, device("opendaq-chat", "1", "peer"))
        self.assertEqual(self.notices, [])
        self.assertEqual(self.instance.added, ["peer"])

    @patch("opendaq_chat.core.room.TIME_BEFORE_NOTICE", 0)
    def test_noticed_once_per_address_after_repeated_failures(self):
        with self.assertLogs("opendaq_chat") as logs:
            self.scan(2, device("opendaq-chat", "1", "peer"))
            self.assertEqual(self.notices, [])
            self.scan(5, device("opendaq-chat", "2", "restarted"),
                      device("opendaq-chat", "3", "other", "\x1b[2J" + "1" * 100, 7421))
        text = ("found a peer at {} but can't connect, a firewall there may be blocking port {}; "
                "they can /update and /connect to you instead")
        self.assertEqual(self.notices, [text.format("10.0.0.1", 7420), text.format("\ufffd[2J" + "1" * 60, 7421)])
        self.assertEqual(len(logs.output), 2)
        self.assertEqual(len(self.instance.added), 12)

    @patch("opendaq_chat.core.room.TIME_BEFORE_NOTICE", 0)
    def test_noticed_again_after_it_connected(self):
        peer = device("opendaq-chat", "1", "peer")
        with self.assertLogs("opendaq_chat"):
            self.scan(3, peer)
            self.room._add = lambda connection_string: None
            self.scan(1, peer)
            del self.room._add
            self.scan(3, peer)
        self.assertEqual(len(self.notices), 2)


class DeliveryTest(unittest.TestCase):
    def test_delivers_only_while_the_peer_is_not_connected_to_me(self):
        room = Room(None, "opendaq-chat", "mine", show_in([]), lambda *args: None, True,
                    SimpleNamespace(dump=lambda: "[]"), server=SimpleNamespace(name="me"))
        peer = room._peers["1"] = Peer("1", "ana")
        peer.connection = SimpleNamespace(can_deliver=True)
        peer.deliver_at = monotonic() - 1
        for hears, delivers in ((Hears(["mine"]), False), (Hears([]), False), (Hears(["mine"], None, ["mine"]), True),
                                (Hears(["mine"]), False)):
            room._update_hears(peer, hears)
            if delivers:
                peer.deliver_at = 0
            room._keep_delivering(peer)
            self.assertEqual(peer.delivering, delivers, hears)
        self.assertEqual(room._to_deliver.get()[2].history, "[]")


class VersionTest(unittest.TestCase):
    def notices(self, mine, *versions, serials=None):
        notices = []
        room = Room(None, "opendaq-chat", "mine", show_in(notices), None, True, None, mine)
        for i, version in enumerate(versions):
            serial = serials[i] if serials else str(i)
            peer = SimpleNamespace(name=f"peer{i}", serial=serial, hears_me=threading.Event())
            room._check_version(peer, version)
            peer.hears_me.set()
            for _ in range(2):
                room._check_version(peer, version)
        return [notice.split()[0] for notice in notices]

    def test_each_newer_version_is_noticed_once(self):
        self.assertEqual(self.notices(5, 4, 5, None, 7, 6, 7, 8), ["peer3", "peer6"])
        self.assertEqual(self.notices(None, 7), [])

    def test_a_peer_is_noticed_once(self):
        self.assertEqual(self.notices(5, 6, 7, 8, serials="aab"), ["peer0", "peer2"])
