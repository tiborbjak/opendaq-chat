"""Connects to a sender and prints each packet received from its `outbox` as one JSON line, until stdin closes."""
import argparse
import json
import sys
import threading

import opendaq as daq


def find_outbox(device):
    return next(s for s in device.signals_recursive if s.local_id == "outbox")


def subscribe(signal, timeout=5):
    """Returns a packet reader once the sender has confirmed the subscription."""
    subscribed = threading.Event()
    mirrored = daq.IMirroredSignalConfig.cast_from(signal)
    mirrored.on_subscribe_complete + daq.EventHandler(lambda sender, args: subscribed.set())
    reader = daq.PacketReader(signal)
    if not subscribed.wait(timeout):
        raise TimeoutError("no subscribe confirmation")
    return reader


def received(reader):
    for packet in reader.read_all():
        if daq.IDataPacket.can_cast_from(packet):
            packet = daq.IDataPacket.cast_from(packet)
            yield {"sample_type": packet.data_descriptor.sample_type.name, "data": bytes(packet.raw_data).decode()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("port", type=int)
    args = parser.parse_args()

    builder = daq.InstanceBuilder()
    builder.global_log_level = daq.LogLevel.Warn
    builder.add_logger_sink(daq.StdErrLoggerSink())
    instance = builder.build()
    device = instance.add_device(f"daq.nd://127.0.0.1:{args.port}")
    reader = subscribe(find_outbox(device))
    closed = threading.Event()
    threading.Thread(target=lambda: (sys.stdin.read(), closed.set()), daemon=True).start()
    print("ready", flush=True)
    while not closed.wait(0.02):
        for record in received(reader):
            print(json.dumps(record), flush=True)
