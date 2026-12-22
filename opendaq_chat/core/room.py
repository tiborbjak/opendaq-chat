"""The side of the app that finds peers, connects to them and receives their messages."""
import logging
import math
import queue
import threading
from time import monotonic

import opendaq as daq

from ..text import clean, clean_name
from .messages import (Delivery, Hears, Reaction, decode, decode_delivery, encode_delivery, encode_hears,
                       parse_address, read_number, read_time)
from .signals import shared_name, shared_signal

log = logging.getLogger("opendaq_chat")

SCAN_INTERVAL = 1
POLL_INTERVAL = 0.05
SUBSCRIBE_TIMEOUT = 5
HEARS_TIMEOUT = 1
CLOSE_TIMEOUT = 5
# A peer that has just started or quit can fail for a moment, and one that can't be reached may still deliver.
FAILURES_BEFORE_NOTICE = 3
TIME_BEFORE_NOTICE = 10
# How long a peer gets to connect to me before I deliver my messages to it. If both did that at the same time,
# they would block each other for 10 seconds.
TIME_TO_CONNECT = 3
DELIVERY_INTERVAL = 3
DELIVERY_TIMEOUT = 15
# How often to try to connect to a peer that delivers its messages. An attempt blocks for seconds.
RETRY_INTERVAL = 30
MAX_ADDRESS_LENGTH = 64


class NotAPeer(Exception):
    """The device must not be in the room. The message is the result of connecting to it."""


def address_of(info):
    """Returns the printable address and port that a discovered device serves on."""
    capability = next(each for each in info.server_capabilities if each.protocol_id == "OpenDAQNativeConfiguration")
    return clean(capability.address_info[0].address)[:MAX_ADDRESS_LENGTH], capability.port


class Connection:
    """My connection to the device of a peer."""

    def __init__(self, device, outbox):
        self.device = device
        self.can_deliver = device.has_property("Deliver")
        self._reader = self._subscribe(outbox)

    @staticmethod
    def _subscribe(outbox):
        subscribed = threading.Event()
        mirrored = daq.IMirroredSignalConfig.cast_from(outbox)
        mirrored.on_subscribe_complete + daq.EventHandler(lambda sender, args: subscribed.set())
        reader = daq.PacketReader(outbox)
        if not subscribed.wait(SUBSCRIBE_TIMEOUT):
            raise TimeoutError("the peer did not confirm the subscription")
        return reader

    def connected(self):
        statuses = self.device.connection_status_container.statuses
        return all(status.name == "Connected" for status in statuses.values())

    def history(self):
        """Returns what the peer offers of the messages so far, or None if it doesn't."""
        if self.device.has_property("History"):
            return str(daq.IFunction.cast_from(self.device.get_property_value("History"))())

    def deliver(self, data):
        daq.IFunction.cast_from(self.device.get_property_value("Deliver"))(daq.String(data))

    def receive(self):
        for packet in self._reader.read_all():
            if daq.IDataPacket.can_cast_from(packet):
                yield bytes(daq.IDataPacket.cast_from(packet).raw_data)


class Peer:
    """A peer that I'm connected to, or that delivers its messages to me."""

    def __init__(self, serial, name):
        self.serial = serial
        self.name = name
        self.hears_me = threading.Event()
        self.left = False
        self.shares = None
        # None while it delivers.
        self.connection = None
        self.delivers_until = 0
        self.connect_at = monotonic() + RETRY_INTERVAL
        # Whether I deliver to it, and when to start or to say again that I'm here.
        self.delivering = False
        self.deliver_at = math.inf
        # Those of the messages received, as some come both ways when it changes.
        self.numbers = set()

    def shared_signal(self):
        connection = self.connection
        return None if self.left or connection is None else shared_signal(connection.device)


def client_instance(log_sink):
    builder = daq.InstanceBuilder()
    builder.add_logger_sink(log_sink)
    builder.global_log_level = daq.LogLevel.Warn
    return builder.build()


class Room:
    """Runs four threads: one adds and removes devices, one receives messages, one fetches
    what was said before and one delivers messages. Only the second can't block.

    A connection only carries messages one way, so peers tell each other who they hear.
    A peer has joined once both directions work.

    A peer that I'm connected to but that can't connect to me, for example because of a firewall,
    doesn't get my messages that way. I deliver them to it with a function of its device.
    """

    def __init__(self, instance, room, serial, emit, send_hears, discovery, history, version=None, server=None):
        self._instance = instance
        self._room = room
        self._serial = serial
        # Called with the name of an event and its contents. Must not block.
        self._emit = emit
        self._send_hears = send_hears
        self._hears_lock = threading.Lock()
        self._discovery = discovery
        self._history = history
        self._version = self._newest_version = version
        self._newer_peers = set()
        self._peers = {}
        self._peers_lock = threading.Lock()
        # When connecting to a discovered peer first failed and how often it has, by its address and port.
        self._failures = {}
        self._server = server
        self._to_deliver = queue.Queue()
        self._tasks = queue.Queue()
        self._to_fetch = queue.Queue()
        self._closing = threading.Event()
        self._threads = [threading.Thread(target=target, daemon=True)
                         for target in (self._manage, self._poll, self._fetch_histories, self._deliver_all)]

    def start(self):
        self._server.on_send = self._deliver_message
        for thread in self._threads:
            thread.start()

    def names(self):
        return sorted(peer.name if peer.hears_me.is_set() else f"{peer.name} (can't hear you)"
                      for peer in list(self._peers.values()))

    def people(self):
        """Returns the peers as frontends get them."""
        return [{"serial": peer.serial, "name": peer.name, "me": False, "hears_me": peer.hears_me.is_set(),
                 "connected": peer.connection is not None, "shares": shared_name(peer)}
                for peer in list(self._peers.values())]

    def peer(self, serial):
        return self._peers.get(serial)

    def alone(self):
        """Returns whether nobody hears me."""
        return not any(peer.hears_me.is_set() for peer in list(self._peers.values()))

    def connect(self, address):
        """Connects in the background. Raises ValueError if the address is malformed."""
        address = parse_address(address)
        self._tasks.put(lambda: self._connect(address))

    def close(self):
        self._closing.set()
        self._tasks.put(lambda: None)
        self._to_fetch.put(None)
        # The one that queues deliveries has to end first.
        if self._threads[1].is_alive():
            self._threads[1].join(CLOSE_TIMEOUT)
        self._deliver_message(encode_hears([]))
        self._to_deliver.put(None)
        for thread in filter(threading.Thread.is_alive, self._threads):
            thread.join(CLOSE_TIMEOUT)

    def disconnect(self):
        """Drops the connections to all peers, once the room is closed."""
        for peer in self._peers.values():
            if peer.connection:
                self._remove(peer.connection.device)

    def _manage(self):
        while not self._closing.is_set():
            try:
                if self._discovery:
                    self._scan()
            except Exception:
                log.exception("scan failed")
            try:
                self._tasks.get(timeout=SCAN_INTERVAL)()
            except queue.Empty:
                pass
            except Exception:
                log.exception("task failed")

    def _scan(self):
        for info in self._instance.available_devices:
            if self._closing.is_set():
                return
            try:
                # Other devices on the network must be left alone.
                if info.manufacturer != self._room:
                    continue
                serial = info.serial_number
                if serial and serial != self._serial and self._should_connect(serial):
                    self._add_discovered(info)
            except Exception:
                log.exception("skipped a discovered device")

    def _should_connect(self, serial):
        peer = self._peers.get(serial)
        return peer is None or peer.connection is None and monotonic() > peer.connect_at

    def _add_discovered(self, info):
        address = address_of(info)
        try:
            self._add(info.connection_string)
        except RuntimeError as error:
            if peer := self._peers.get(info.serial_number):
                peer.connect_at = monotonic() + RETRY_INTERVAL
            else:
                self._count_failure(address, error)
                return
        self._failures.pop(address, None)

    def _count_failure(self, address, error):
        since, count = self._failures.get(address, (monotonic(), 0))
        if count is None:
            return
        host, port = address
        if count == 0:
            log.warning("could not connect to the peer at %s port %s: %s", host, port, clean(str(error)))
        count += 1
        if count >= FAILURES_BEFORE_NOTICE and monotonic() - since >= TIME_BEFORE_NOTICE:
            count = None
            self._emit("peer_unreachable", host=host, port=port)
        self._failures[address] = since, count

    def _connect(self, address):
        name = ""
        try:
            peer = self._add(f"daq.nd://{address}")
            name = peer.name
            one_way = not peer.connection.can_deliver and not peer.hears_me.wait(HEARS_TIMEOUT)
            result = "connected_one_way" if one_way else "connected"
        except NotAPeer as error:
            result = str(error)
        except Exception as error:
            log.exception("could not connect to %s", address)
            result = "already_connected" if "already exists" in str(error) else "failed"
        self._emit("connection", address=address, name=name, result=result)

    def _add(self, connection_string):
        device = self._instance.add_device(connection_string)
        try:
            serial = device.info.serial_number
            if device.info.manufacturer != self._room:
                raise NotAPeer("not_a_peer")
            if serial == self._serial:
                raise NotAPeer("myself")
            known = self._peers.get(serial)
            if known and known.connection:
                raise NotAPeer("already_connected")
            outbox = next((signal for signal in device.signals if signal.local_id == "outbox"), None)
            if outbox is None:
                raise NotAPeer("not_a_peer")
            connection = Connection(device, outbox)
        except Exception:
            self._remove(device)
            raise
        with self._peers_lock:
            peer = self._peers.setdefault(serial, Peer(serial, clean_name(device.name)))
            peer.connection = connection
        if connection.can_deliver:
            peer.deliver_at = monotonic() + TIME_TO_CONNECT
        self._tell_hears()
        self._to_fetch.put(peer)
        return peer

    def _fetch_histories(self):
        while (peer := self._to_fetch.get()) and not self._closing.is_set():
            try:
                connection = peer.connection
                data = connection.history() if connection else None
                if data is not None:
                    self._merge_history(data)
            except Exception as error:
                log.warning("no history from %r: %s", peer.name, clean(str(error)))

    def _merge_history(self, data):
        if new := self._history.merge(data):
            self._emit("history_merged", messages=[entry.plain() for entry in new])

    def _tell_hears(self):
        # Locked as a whole, so an older list can't follow a newer one.
        with self._hears_lock:
            peers = list(self._peers.values())
            self._send_hears([peer.serial for peer in peers], self._version,
                             [peer.serial for peer in peers if peer.connection is None])

    def _remove(self, device):
        try:
            self._instance.remove_device(device)
        except Exception:
            log.exception("could not remove a device")

    def _deliver_all(self):
        while item := self._to_deliver.get():
            peer, connection, delivery = item
            if peer.connection is not connection:
                continue
            try:
                connection.deliver(encode_delivery(delivery))
            except Exception as error:
                log.warning("could not deliver to %r: %s", peer.name, clean(str(error)))

    def _deliver(self, peer, **content):
        if connection := peer.connection:
            self._to_deliver.put((peer, connection, Delivery(self._serial, self._server.name, **content)))

    def _deliver_message(self, data):
        for peer in list(self._peers.values()):
            if peer.delivering:
                self._deliver(peer, message=data)

    def _keep_delivering(self, peer):
        if monotonic() < peer.deliver_at:
            return
        peer.deliver_at = monotonic() + DELIVERY_INTERVAL
        if not peer.delivering:
            # Set first, so no message is missing from both.
            peer.delivering = True
            self._deliver(peer, history=self._history.dump())
        self._deliver(peer, message=encode_hears([each.serial for each in list(self._peers.values())], self._version))

    def _receive_delivery(self, data):
        try:
            delivery = decode_delivery(data)
        except ValueError as error:
            log.warning("delivery skipped: %s", error)
            return
        if delivery.serial == self._serial:
            return
        with self._peers_lock:
            peer = self._peers.setdefault(delivery.serial, Peer(delivery.serial, delivery.name))
        peer.delivers_until = monotonic() + DELIVERY_TIMEOUT
        if delivery.message is not None:
            self._receive(peer, delivery.message, delivered=True)
            return
        try:
            self._merge_history(delivery.history)
        except ValueError as error:
            log.warning("no history from %r: %s", peer.name, error)

    def _poll(self):
        while not self._closing.wait(POLL_INTERVAL):
            while not self._server.deliveries.empty():
                try:
                    self._receive_delivery(self._server.deliveries.get())
                except Exception:
                    log.exception("could not handle a delivery")
            for peer in list(self._peers.values()):
                try:
                    self._poll_peer(peer)
                except Exception:
                    log.exception("dropping %r", peer.name)
                    self._drop(peer, peer.connection)

    def _poll_peer(self, peer):
        connection = peer.connection
        if connection is None:
            if monotonic() > peer.delivers_until:
                self._drop(peer, None)
            return
        # Checked before reading, so the last messages of a peer that left are still shown.
        connected = connection.connected()
        for data in connection.receive():
            self._receive(peer, data)
        if connected:
            self._keep_delivering(peer)
            if peer.hears_me.is_set():
                self._check_shares(peer)
        else:
            self._drop(peer, connection)

    def _receive(self, peer, data, delivered=False):
        try:
            message, number = decode(data), read_number(data)
        except ValueError as error:
            log.warning("message from %r skipped: %s", peer.name, error)
            return
        if isinstance(message, Hears):
            # Once connected, a delivered one can be older than the last one received.
            if not delivered or peer.connection is None:
                self._update_hears(peer, message)
            return
        if number is not None:
            if number in peer.numbers:
                return
            peer.numbers.add(number)
        if isinstance(message, Reaction):
            entry, changed = self._history.react(peer.serial, message)
            if changed or entry is None:
                self._emit("reaction", serial=peer.serial, name=peer.name, emoji=message.emoji, removed=message.removed,
                           message=entry.plain() if entry else {}, own=False, alone=False)
        elif self._history.add(peer.serial, peer.name, *message):
            sent = read_time(data, message.time)
            self._emit("message", message=self._history.message(peer.serial, peer.name, sent, message.text), own=False,
                       alone=False)

    def _update_hears(self, peer, message):
        hears_me = self._serial in message.serials
        if peer.connection is None:
            if not hears_me:
                self._drop(peer, None)
                return
        elif hears_me and self._serial not in message.delivering:
            peer.delivering = False
            peer.deliver_at = math.inf
        elif peer.connection.can_deliver and not hears_me and peer.hears_me.is_set():
            peer.deliver_at = monotonic() + (0 if peer.delivering else TIME_TO_CONNECT)
        self._update_hears_me(peer, hears_me)
        self._check_version(peer, message.version)

    def _update_hears_me(self, peer, hears_me):
        if hears_me and not peer.hears_me.is_set():
            peer.hears_me.set()
            self._emit("joined", serial=peer.serial, name=peer.name)
            # The peer missed any list that was sent before it heard me.
            self._tell_hears()
        elif not hears_me and peer.hears_me.is_set():
            peer.hears_me.clear()
            self._emit("left", serial=peer.serial, name=peer.name)

    def _check_shares(self, peer):
        try:
            signal = peer.shared_signal()
        except Exception:
            # The shared device can go away while it is looked at.
            log.warning("could not see what %r shares", peer.name, exc_info=True)
            return
        if signal and not peer.shares:
            peer.shares = clean_name(signal.name)
            self._emit("sharing_started", serial=peer.serial, name=peer.name, signal=peer.shares)
        elif peer.shares and not signal:
            self._emit("sharing_stopped", serial=peer.serial, name=peer.name, signal=peer.shares)
            peer.shares = None

    def _check_version(self, peer, version):
        if not peer.hears_me.is_set() or None in (version, self._version) or peer.serial in self._newer_peers:
            return
        if version > self._newest_version:
            self._newest_version = version
            self._newer_peers.add(peer.serial)
            self._emit("newer_version", serial=peer.serial, name=peer.name, version=version)

    def _drop(self, peer, connection):
        """Drops the peer unless it has another connection by now."""
        with self._peers_lock:
            if self._peers.get(peer.serial) is not peer or peer.connection is not connection:
                return
            del self._peers[peer.serial]
        peer.left = True
        if connection:
            self._tasks.put(lambda: self._remove(connection.device))
        self._update_hears_me(peer, False)
        self._tell_hears()
