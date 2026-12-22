"""A peer that is announced on the given port, where nothing answers."""
import os
import sys
import tempfile
import uuid
from types import SimpleNamespace

import opendaq as daq

from opendaq_chat.cli import room_id
from opendaq_chat.server import Server

log_file, log_path = tempfile.mkstemp(suffix=".log")
os.close(log_file)
server = Server("blocked", uuid.uuid4().hex, room_id(), [int(sys.argv[1])], True, SimpleNamespace(dump=lambda: "[]"),
                daq.BasicFileLoggerSink(log_path))
server.stop()
server._server.enable_discovery()
print("ready", flush=True)
sys.stdin.read()
