"""The core without a frontend. Each line of stdin is a JSON list of a call or a property and the arguments, and each
line of stdout an event or a result."""
import json
import logging
import sys
import threading

from opendaq_chat.core import Chat


def write(content):
    sys.stdout.write(json.dumps(content) + "\n")
    sys.stdout.flush()


def follow():
    while chat.wait_for_events():
        for event in chat.read_events():
            write(event)


logging.disable()  # it would end up between the events
chat = Chat(*json.loads(sys.argv[1]))
chat.start()
threading.Thread(target=follow, daemon=True).start()
for line in sys.stdin:
    name, *arguments = json.loads(line)
    found = getattr(chat, name)
    write({"result": found(*arguments) if callable(found) else found})
