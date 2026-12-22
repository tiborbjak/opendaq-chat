"""A peer with an unclean name that returns the given history and sends the bytes given as hex on each line of stdin."""
import os
import sys
import tempfile
import uuid
from types import SimpleNamespace

import opendaq as daq

from opendaq_chat.cli import room_id
from opendaq_chat.core.server import Server

log_file, log_path = tempfile.mkstemp(suffix=".log")
os.close(log_file)
server = Server("mal\x1b[31m\nlory", uuid.uuid4().hex, room_id(), [int(sys.argv[1])], False,
                SimpleNamespace(dump=lambda: sys.argv[2]), daq.BasicFileLoggerSink(log_path))
server._instance.root_device.remove_property("Deliver")
print("ready", flush=True)
for line in sys.stdin:
    server.send_bytes(bytes.fromhex(line))
