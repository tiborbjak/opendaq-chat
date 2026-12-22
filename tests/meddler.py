"""Connects to the peer on the given port and tries to change it and the device it shares."""
import os
import sys
import tempfile

import opendaq as daq

from opendaq_chat.core.room import client_instance

log_file, log_path = tempfile.mkstemp(suffix=".log")
os.close(log_file)
instance = client_instance(daq.BasicFileLoggerSink(log_path))
peer = instance.add_device(f"daq.nd://127.0.0.1:{sys.argv[1]}")
shared = peer.devices[0]
for change in (lambda: shared.set_property_value("GlobalSampleRate", 1e6),
               lambda: shared.channels_recursive[0].set_property_value("Amplitude", 1.0),
               lambda: peer.remove_device(shared),
               lambda: peer.add_device("daqref://device1")):
    try:
        change()
        print("changed")
    except RuntimeError as error:
        print(str(error).replace("\n", " "))
print("done", flush=True)
