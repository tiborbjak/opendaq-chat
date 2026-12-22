"""A client that isn't a chat app. Prints each message as the peer on the given port shows it, and sends each line of
stdin. Like openDAQ's GUI, it queues the peer's events and handles them in its main thread."""
import os
import queue
import sys
import tempfile
import threading

import opendaq as daq

from opendaq_chat.core.room import client_instance

log_file, log_path = tempfile.mkstemp(suffix=".log")
os.close(log_file)
instance = client_instance(daq.BasicFileLoggerSink(log_path))
peer = instance.add_device(f"daq.nd://127.0.0.1:{sys.argv[1]}")
lines = queue.Queue()
threading.Thread(target=lambda: [lines.put(line.rstrip("\n")) for line in sys.stdin], daemon=True).start()


def show(sender, args):
    if args.event_name == "PropertyValueChanged":
        print("chat:", " | ".join(peer.get_property_value("Chat")), flush=True)


def call(name, *args):
    print(f"{name}:", daq.IFunction.cast_from(peer.get_property_value(name))(*args), flush=True)


peer.on_component_core_event + daq.QueuedEventHandler(show)
print("ready:", " | ".join(peer.get_property_value("Chat")), flush=True)
try:
    peer.set_property_value("Chat", ["made up"])
except RuntimeError as error:
    print("not changed:", str(error).split("\n")[0], flush=True)
call("Who")
while True:
    daq.event_queue.process_events()
    try:
        call("Send", lines.get(timeout=0.05))
    except queue.Empty:
        pass
