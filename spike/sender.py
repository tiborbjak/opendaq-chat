"""Serves an `outbox` signal and sends each JSON string read from stdin as one packet."""
import argparse
import json
import sys
import time
import uuid

import numpy as np
import opendaq as daq


def build_instance(name, serial):
    info = daq.DeviceInfoConfig(name, "")
    info.manufacturer = "opendaq-chat"
    info.serial_number = serial
    builder = daq.InstanceBuilder()
    builder.global_log_level = daq.LogLevel.Warn
    builder.add_logger_sink(daq.StdErrLoggerSink())
    builder.default_root_device_info = info
    # A receiver can't add two devices with the same local id.
    builder.default_root_device_local_id = f"opendaq-chat-{serial}"
    instance = builder.build()
    # The default root device ignores the name in its info.
    instance.root_device.name = name
    return instance


def add_outbox(instance):
    signals = daq.IFolderConfig.cast_from(instance.root_device.get_item("Sig"))
    descriptor = daq.DataDescriptorBuilder()
    descriptor.sample_type = daq.SampleType.UInt8
    outbox = daq.SignalWithDescriptor(instance.context, descriptor.build(), signals, "outbox", None)
    signals.add_item(outbox)
    return outbox


def add_server(instance, port):
    server_type = instance.available_server_types["OpenDAQNativeStreaming"]
    config = daq.IServerType.cast_from(server_type).create_default_config()
    config.set_property_value("NativeStreamingPort", port)
    return instance.add_server("OpenDAQNativeStreaming", config)


def send(outbox, text):
    data = json.dumps({"time": time.time(), "text": text}, ensure_ascii=False).encode()
    packet = daq.DataPacket(daq.ISignal.cast_from(outbox).descriptor, len(data), 0)
    np.frombuffer(packet.raw_data, np.uint8)[:] = np.frombuffer(data, np.uint8)
    outbox.send_packet(packet)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("port", type=int)
    parser.add_argument("--name", default="sender")
    parser.add_argument("--serial", default=uuid.uuid4().hex)
    parser.add_argument("--signal-last", action="store_true", help="add the signal after the server")
    args = parser.parse_args()

    instance = build_instance(args.name, args.serial)
    if args.signal_last:
        add_server(instance, args.port)
        outbox = add_outbox(instance)
    else:
        outbox = add_outbox(instance)
        add_server(instance, args.port)
    print("ready", flush=True)
    for line in sys.stdin:
        send(outbox, json.loads(line))
