"""The side of the app that peers connect to: a device with a signal and two functions."""
import queue
import threading
from datetime import datetime

import opendaq as daq

from .messages import add_number, encode, encode_hears, encode_reaction
from .signals import shared_signal

SAMPLE_RATE = 100.0
# Slow enough to see the wave in a plot.
FREQUENCY = 0.3


class Server:
    left = False

    def __init__(self, name, serial, room, ports, discovery, history, log_sink):
        """Serves on the first of the ports that is free. Raises the error of the last one if none is."""
        info = daq.DeviceInfoConfig(name, "")
        info.manufacturer = room
        info.serial_number = serial
        builder = daq.InstanceBuilder()
        builder.add_logger_sink(log_sink)
        builder.global_log_level = daq.LogLevel.Warn
        if discovery:
            builder.add_discovery_server("mdns")
        builder.default_root_device_info = info
        # A peer can't add two devices with the same local id.
        builder.default_root_device_local_id = f"opendaq-chat-{serial}"
        self._instance = builder.build()
        # The default root device ignores the name in its info.
        self._instance.root_device.name = name

        signals = daq.IFolderConfig.cast_from(self._instance.root_device.get_item("Sig"))
        descriptor = daq.DataDescriptorBuilder()
        descriptor.sample_type = daq.SampleType.UInt8
        self._descriptor = descriptor.build()
        self._outbox = daq.SignalWithDescriptor(self._instance.context, self._descriptor, signals, "outbox", None)
        signals.add_item(self._outbox)

        returns_string = daq.CallableInfo(None, daq.CoreType.ctString, False)
        self._instance.root_device.add_property(daq.FunctionProperty("History", returns_string, False))
        self._instance.root_device.set_property_value("History", daq.Function(lambda *args: daq.String(history.dump())))

        # Otherwise peers can change my device, and even make it connect to others.
        read_only = daq.PermissionMaskBuilder()
        read_only.read()
        read_only.execute()
        permissions = daq.PermissionsBuilder()
        permissions.assign("everyone", read_only)
        self._instance.root_device.permission_manager.permissions = permissions.build()

        # What peers deliver that I'm not connected to.
        self.deliveries = queue.Queue()
        arguments = daq.List()
        arguments.append(daq.ArgumentInfo("delivery", daq.CoreType.ctString))
        takes_string = daq.CallableInfo(arguments, daq.CoreType.ctString, False)
        self._instance.root_device.add_property(daq.FunctionProperty("Deliver", takes_string, False))
        self._instance.root_device.set_property_value("Deliver", daq.Function(self._take_delivery))

        self.name = name
        # Called with every message that is sent, in order.
        self.on_send = lambda data: None
        self._sent = 0
        self.serial = serial
        self._history = history
        self._send_lock = threading.Lock()
        self.port, self._server = self._serve(ports)
        if discovery:
            self._server.enable_discovery()

    def _take_delivery(self, delivery):
        self.deliveries.put(str(delivery))
        return daq.String("")

    def _serve(self, ports):
        server_type = daq.IServerType.cast_from(self._instance.available_server_types["OpenDAQNativeStreaming"])
        config = server_type.create_default_config()
        for port in ports:
            config.set_property_value("NativeStreamingPort", port)
            try:
                return port, self._instance.add_server("OpenDAQNativeStreaming", config)
            except RuntimeError:
                if port == ports[-1]:
                    raise

    def offer(self, send, who):
        """Adds what clients that aren't chat apps can use. Both functions return a string."""
        text = [daq.ArgumentInfo("Text", daq.CoreType.ctString)]
        properties = [daq.FunctionPropertyBuilder("Send", daq.CallableInfo(text, daq.CoreType.ctString, False)),
                      daq.FunctionPropertyBuilder("Who", daq.CallableInfo(None, daq.CoreType.ctString, False)),
                      daq.ListPropertyBuilder("Chat", daq.List())]
        descriptions = ["Posts a text as the user of this app", "Tells who is in the room", "The last messages"]
        for prop, description in zip(properties, descriptions):
            prop.description = description
            prop.read_only = True
            self._instance.root_device.add_property(prop.build())
        self._show("Send", daq.Function(send))
        self._show("Who", daq.Function(who))

    def show(self, lines):
        self._show("Chat", lines)

    def _show(self, name, value):
        daq.IPropertyObjectProtected.cast_from(self._instance.root_device).set_protected_property_value(name, value)

    def stop(self):
        # Not with `remove_server`, which can deadlock in openDAQ when a peer disconnects at the same time.
        self._server.stop()

    def shared_signal(self):
        return shared_signal(self._instance.root_device)

    def share(self):
        """Adds openDAQ's simulated device, which runs in this process, for peers to read."""
        device_type = daq.IDeviceType.cast_from(self._instance.available_device_types["daqref"])
        config = device_type.create_default_config()
        config.set_property_value("NumberOfChannels", 1)
        device = self._instance.add_device("daqref://device0", config)
        device.set_property_value("GlobalSampleRate", SAMPLE_RATE)
        device.channels_recursive[0].set_property_value("Frequency", FREQUENCY)

    def unshare(self):
        for device in self._instance.devices:
            self._instance.remove_device(device)

    def send(self, text):
        """Returns the time that the message carries."""
        now = datetime.now()
        # Kept before it is sent, so a peer that connects in between doesn't miss it.
        self._history.add(self.serial, self.name, now, text)
        self._send(encode(text, now.timestamp()))
        return now

    def send_hears(self, serials, version, delivering):
        self._send(encode_hears(serials, version, delivering))

    def send_reaction(self, reaction):
        self._send(encode_reaction(reaction))

    def _send(self, message):
        # A signal can only send from one thread at a time.
        with self._send_lock:
            self._sent += 1
            data = add_number(message, self._sent)
            self.send_bytes(data)
            self.on_send(data)

    def send_bytes(self, data):
        packet = daq.DataPacket(self._descriptor, len(data), 0)
        memoryview(packet.raw_data)[:] = data
        self._outbox.send_packet(packet)
