"""The side of the app that peers connect to: a device with an `outbox` signal."""
import threading
import time

import opendaq as daq

from .messages import encode, encode_hears


class Server:
    def __init__(self, name, serial, room, ports, discovery, log_sink):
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

        self._send_lock = threading.Lock()
        self.port, self._server = self._serve(ports)
        if discovery:
            self._server.enable_discovery()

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

    def stop(self):
        # Not with `remove_server`, which can deadlock in openDAQ when a peer disconnects at the same time.
        self._server.stop()

    def send(self, text):
        self.send_bytes(encode(text, time.time()))

    def send_hears(self, serials, version):
        self.send_bytes(encode_hears(serials, version))

    def send_bytes(self, data):
        packet = daq.DataPacket(self._descriptor, len(data), 0)
        memoryview(packet.raw_data)[:] = data
        # A signal can only send from one thread at a time.
        with self._send_lock:
            self._outbox.send_packet(packet)
