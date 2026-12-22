"""The side of the app that finds peers, connects to them and receives their messages."""
import logging
import queue
import threading

import opendaq as daq

from .messages import clean_name, decode, parse_address

log = logging.getLogger("opendaq_chat")

SCAN_INTERVAL = 3
POLL_INTERVAL = 0.05
SUBSCRIBE_TIMEOUT = 5
CLOSE_TIMEOUT = 5


class NotAPeer(Exception):
    """The device must not be in the room."""


class Peer:
    def __init__(self, device, serial, outbox):
        self.device = device
        self.serial = serial
        self.name = clean_name(device.name)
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
    """Runs two threads: one adds and removes devices, which can block, the other receives messages."""

    def __init__(self, instance, room, serial, screen, discovery):
        self._instance = instance
        self._room = room
        self._serial = serial
        self._screen = screen
        self._discovery = discovery
        self._peers = {}
        self._tasks = queue.Queue()
        self._closing = threading.Event()
        self._threads = [threading.Thread(target=target, daemon=True) for target in (self._manage, self._poll)]

    def start(self):
        for thread in self._threads:
            thread.start()

    def names(self):
        return sorted(peer.name for peer in list(self._peers.values()))

    def connect(self, address):
        """Connects in the background. Raises ValueError if the address is malformed."""
        address = parse_address(address)
        self._tasks.put(lambda: self._connect(address))

    def close(self):
        self._closing.set()
        self._tasks.put(lambda: None)
        for thread in filter(threading.Thread.is_alive, self._threads):
            thread.join(CLOSE_TIMEOUT)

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
                    self._add(info.connection_string)
            except Exception:
                log.exception("skipped a discovered device")

    def _connect(self, address):
        try:
            self._add(f"daq.nd://{address}")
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
        self._screen.notice(f"{peer.name} joined")
        self._peers[serial] = peer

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
                time, text = decode(data)
            except ValueError as error:
                log.warning("message from %r skipped: %s", peer.name, error)
                continue
            self._screen.message(time, peer.name, text)
        if not connected:
            self._drop(peer)

    def _drop(self, peer):
        if self._peers.pop(peer.serial, None):
            self._tasks.put(lambda: self._remove(peer.device))
            self._screen.notice(f"{peer.name} left")
