"""A peer with an unclean name that returns the given history and sends the bytes given as hex on each line of stdin.

In the history, SERIAL stands for its own serial number and PADDING for more spaces than are allowed. A third argument is how many seconds the history takes."""
import os
import sys
import tempfile
import time
import uuid
from types import SimpleNamespace

import opendaq as daq

from opendaq_chat.core.chat import room_id
from opendaq_chat.core.history import MAX_BYTES
from opendaq_chat.core.server import Server

log_file, log_path = tempfile.mkstemp(suffix=".log")
os.close(log_file)
room = room_id(os.environ["OPENDAQ_CHAT_ROOM"])


def dump():
    time.sleep(float(sys.argv[3]) if len(sys.argv) > 3 else 0)
    return sys.argv[2].replace("SERIAL", server.serial).replace("PADDING", " " * MAX_BYTES)


server = Server("mal\x1b[31m\nlory", uuid.uuid4().hex, room, [int(sys.argv[1])], False,
                SimpleNamespace(dump=dump), daq.BasicFileLoggerSink(log_path))
server._instance.root_device.remove_property("Deliver")
print("ready", flush=True)
for line in sys.stdin:
    server.send_bytes(bytes.fromhex(line))
