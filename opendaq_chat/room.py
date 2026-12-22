"""The side of the app that finds peers, connects to them and receives their messages."""
import logging
import queue
import threading

import opendaq as daq

from .history import describe_reaction, message_key
from .messages import Hears, Reaction, clean, clean_name, decode, parse_address
from .plot import shared_signal

log = logging.getLogger("opendaq_chat")

SCAN_INTERVAL = 1
POLL_INTERVAL = 0.05
SUBSCRIBE_TIMEOUT = 5
HEARS_TIMEOUT = 1
CLOSE_TIMEOUT = 5
# A peer that has just started or quit can fail once or twice.
FAILURES_BEFORE_NOTICE = 3
MAX_ADDRESS_LENGTH = 64


class NotAPeer(Exception):
    """The device must not be in the room."""


def address_of(info):
    """Returns the printable address and port that a discovered device serves on."""
    capability = next(each for each in info.server_capabilities if each.protocol_id == "OpenDAQNativeConfiguration")
    return clean(capability.address_info[0].address)[:MAX_ADDRESS_LENGTH], capability.port


class Peer:
    def __init__(self, device, serial, outbox):
        self.device = device
        self.serial = serial
        self.name = clean_name(device.name)
        self.hears_me = threading.Event()
        self.left = False
        self.shares = None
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

    def shared_signal(self):
        return None if self.left else shared_signal(self.device)

    def receive(self):
        for packet in self._reader.read_all():
            if daq.IDataPacket.can_cast_from(packet):
                yield bytes(daq.IDataPacket.cast_from(packet).raw_data)


def client_instance(log_sink):
    builder = daq.InstanceBuilder()
    builder.add_logger_sink(log_sink)
    builder.global_log_level = daq.LogLevel.Warn
    return builder.build()


class Room:
    """Runs three threads: one adds and removes devices, one receives messages and one
    fetches what was said before. The first and the last can block.

    A connection only carries messages one way, so peers tell each other who they hear.
    A peer has joined once both directions work.
    """

    def __init__(self, instance, room, serial, screen, send_hears, discovery, history, version=None):
        self._instance = instance
        self._room = room
        self._serial = serial
        self._screen = screen
        self._send_hears = send_hears
        self._hears_lock = threading.Lock()
        self._discovery = discovery
        self._history = history
        self._version = self._newest_version = version
        self._newer_peers = set()
        self._peers = {}
        # How often connecting to a discovered peer has failed, by its address and port.
        self._failures = {}
        self._tasks = queue.Queue()
        self._to_fetch = queue.Queue()
        self._closing = threading.Event()
        self._threads = [threading.Thread(target=target, daemon=True)
                         for target in (self._manage, self._poll, self._fetch_histories)]

    def start(self):
        for thread in self._threads:
            thread.start()

    def names(self):
        return sorted(peer.name if peer.hears_me.is_set() else f"{peer.name} (can't hear you)"
                      for peer in list(self._peers.values()))

    def named(self, name):
        """Returns the peers with this name."""
        return [peer for peer in list(self._peers.values()) if peer.name == name]

    def warn_if_alone(self):
        if not any(peer.hears_me.is_set() for peer in list(self._peers.values())):
            self._screen.notice("nobody has joined yet, so this may not have reached anyone")

    def connect(self, address):
        """Connects in the background. Raises ValueError if the address is malformed."""
        address = parse_address(address)
        self._tasks.put(lambda: self._connect(address))

    def close(self):
        self._closing.set()
        self._tasks.put(lambda: None)
        self._to_fetch.put(None)
        for thread in filter(threading.Thread.is_alive, self._threads):
            thread.join(CLOSE_TIMEOUT)

    def disconnect(self):
        """Drops the connections to all peers, once the room is closed."""
        for peer in self._peers.values():
            self._remove(peer.device)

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
                if serial and serial != self._serial and serial not in self._peers:
                    self._add_discovered(info)
            except Exception:
                log.exception("skipped a discovered device")

    def _add_discovered(self, info):
        address = address_of(info)
        try:
            self._add(info.connection_string)
        except RuntimeError as error:
            self._count_failure(address, error)
        else:
            self._failures.pop(address, None)

    def _count_failure(self, address, error):
        count = self._failures[address] = self._failures.get(address, 0) + 1
        if count > FAILURES_BEFORE_NOTICE:
            return
        host, port = address
        log.warning("could not connect to the peer at %s port %s: %s", host, port, clean(str(error)))
        if count == FAILURES_BEFORE_NOTICE:
            self._screen.notice(f"found a peer at {host} but can't connect, a firewall there may be blocking port {port}")

    def _connect(self, address):
        try:
            peer = self._add(f"daq.nd://{address}")
            if not peer.hears_me.wait(HEARS_TIMEOUT):
                self._screen.notice(f"connected to {peer.name}, who can't hear you until they connect to you")
        except NotAPeer as error:
            self._screen.notice(f"{address}: {error}")
        except Exception as error:
            log.exception("could not connect to %s", address)
            duplicate = "already exists" in str(error)
            self._screen.notice(f"{address}: already connected" if duplicate else f"could not connect to {address}")

    def _add(self, connection_string):
        device = self._instance.add_device(connection_string)
        try:
            serial = device.info.serial_number
            if device.info.manufacturer != self._room:
                raise NotAPeer("not a chat peer")
            if serial == self._serial:
                raise NotAPeer("that's you")
            if serial in self._peers:
                raise NotAPeer("already connected")
            outbox = next((signal for signal in device.signals if signal.local_id == "outbox"), None)
            if outbox is None:
                raise NotAPeer("not a chat peer")
            peer = Peer(device, serial, outbox)
        except Exception:
            self._remove(device)
            raise
        self._peers[serial] = peer
        self._tell_hears()
        self._to_fetch.put(peer)
        return peer

    def _fetch_histories(self):
        while (peer := self._to_fetch.get()) and not self._closing.is_set():
            try:
                data = peer.history()
                if data is not None:
                    self._screen.history(self._history.merge(data))
            except Exception as error:
                log.warning("no history from %r: %s", peer.name, clean(str(error)))

    def _tell_hears(self):
        # Locked as a whole, so an older list can't follow a newer one.
        with self._hears_lock:
            self._send_hears(list(self._peers), self._version)

    def _remove(self, device):
        try:
            self._instance.remove_device(device)
        except Exception:
            log.exception("could not remove a device")

    def _poll(self):
        while not self._closing.wait(POLL_INTERVAL):
            for peer in list(self._peers.values()):
                try:
                    self._poll_peer(peer)
                except Exception:
                    log.exception("dropping %r", peer.name)
                    self._drop(peer)

    def _poll_peer(self, peer):
        # Checked before reading, so the last messages of a peer that left are still shown.
        connected = peer.connected()
        for data in peer.receive():
            try:
                message = decode(data)
            except ValueError as error:
                log.warning("message from %r skipped: %s", peer.name, error)
                continue
            if isinstance(message, Hears):
                self._update_hears_me(peer, self._serial in message.serials)
                self._check_version(peer, message.version)
            elif isinstance(message, Reaction):
                entry, changed = self._history.react(peer.serial, message)
                if changed or entry is None:
                    self._screen.reaction(describe_reaction(peer.name, message, entry), entry,
                                          rings=not message.removed)
            elif self._history.add(peer.serial, peer.name, *message):
                self._screen.message(message.time, peer.name, message.text, message_key(peer.serial, *message))
        if not connected:
            self._drop(peer)
        elif peer.hears_me.is_set():
            self._check_shares(peer)

    def _update_hears_me(self, peer, hears_me):
        if hears_me and not peer.hears_me.is_set():
            peer.hears_me.set()
            self._screen.notice(f"{peer.name} joined")
            # The peer missed any list that was sent before it heard me.
            self._tell_hears()
        elif not hears_me and peer.hears_me.is_set():
            peer.hears_me.clear()
            self._screen.notice(f"{peer.name} left")

    def _check_shares(self, peer):
        try:
            signal = peer.shared_signal()
        except Exception:
            # The shared device can go away while it is looked at.
            log.warning("could not see what %r shares", peer.name, exc_info=True)
            return
        if signal and not peer.shares:
            peer.shares = clean_name(signal.name)
            self._screen.notice(f"{peer.name} is sharing {peer.shares}, type /plot {peer.name} to see it")
        elif peer.shares and not signal:
            self._screen.notice(f"{peer.name} stopped sharing {peer.shares}")
            peer.shares = None

    def _check_version(self, peer, version):
        if not peer.hears_me.is_set() or None in (version, self._version) or peer.serial in self._newer_peers:
            return
        if version > self._newest_version:
            self._newest_version = version
            self._newer_peers.add(peer.serial)
            self._screen.notice(f"{peer.name} has a newer version, type /update to get it")

    def _drop(self, peer):
        if self._peers.pop(peer.serial, None):
            peer.left = True
            self._tasks.put(lambda: self._remove(peer.device))
            self._update_hears_me(peer, False)
            self._tell_hears()
