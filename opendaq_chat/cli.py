import argparse
import logging
import os
import signal
import sys
import tempfile
import threading
import uuid

import opendaq as daq

from .messages import DEFAULT_PORT, MAX_MESSAGE_BYTES, clean, clean_name, encode
from .room import Room, client_instance
from .server import Server

PORTS_TO_TRY = 20
HELP = "* commands: /who, /connect <host[:port]>, /quit"

log = logging.getLogger("opendaq_chat")
print_lock = threading.Lock()


def show(line):
    """Never raises, so a closed terminal can't stop the threads that call it."""
    try:
        with print_lock:
            print(line, flush=True)
    except Exception:
        log.exception("could not print")


def room_id():
    """Returns the manufacturer that peers in this room have. The prefix keeps real devices out of any room."""
    room = os.environ.get("OPENDAQ_CHAT_ROOM")
    return f"opendaq-chat-{room}" if room else "opendaq-chat"


def open_log():
    """Returns the path of a new log file and an openDAQ sink that writes to it, as the app itself does."""
    file, path = tempfile.mkstemp(prefix="opendaq-chat-", suffix=".log")
    os.close(file)
    logging.basicConfig(filename=path, encoding="utf-8", format="[%(asctime)s] [%(name)s] [%(levelname)s] %(message)s")
    return path, daq.BasicFileLoggerSink(path)


def handle_line(line, name, server, room):
    """Returns False when the user wants to quit."""
    line = line.strip()
    command, _, argument = line.partition(" ")
    if command == "/quit":
        return False
    if command == "/who":
        show("* here: " + ", ".join([f"{name} (you)", *room.names()]))
    elif command == "/connect":
        try:
            room.connect(argument.strip())
        except ValueError as error:
            show(f"* {error}")
    elif line.startswith("/"):
        show(HELP)
    elif len(encode(line, 0)) > MAX_MESSAGE_BYTES - 100:
        show("* message too long, not sent")
    elif line:
        server.send(line)
    return True


def chat(name, server, room):
    try:
        for line in sys.stdin:
            try:
                if not handle_line(line, name, server, room):
                    return
            except Exception:
                log.exception("could not handle the line")
                show("* that didn't work, see the log")
    except KeyboardInterrupt:
        pass


def main():
    parser = argparse.ArgumentParser(prog="opendaq-chat", description="Chat with everyone on the local network.")
    parser.add_argument("--name", required=True, help="the name others see")
    parser.add_argument("--port", type=int, help=f"port to serve on (default: the first free one from {DEFAULT_PORT} up)")
    parser.add_argument("--no-discovery", action="store_true", help="only connect with /connect, and stay unlisted")
    args = parser.parse_args()
    if args.port is not None and not 0 < args.port < 65536:
        parser.error("--port must be from 1 to 65535")
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(errors="replace")

    name = clean_name(args.name)
    serial = uuid.uuid4().hex
    discovery = not args.no_discovery
    ports = [args.port] if args.port else range(DEFAULT_PORT, DEFAULT_PORT + PORTS_TO_TRY)
    log_path, log_sink = open_log()
    try:
        server = Server(name, serial, room_id(), ports, discovery, log_sink)
    except RuntimeError as error:
        log.exception("could not start the server")
        where = f"port {args.port}" if args.port else f"any port from {ports[0]} to {ports[-1]}"
        sys.exit(f"opendaq-chat: can't serve on {where}: {clean(str(error))}")
    room = Room(client_instance(log_sink), room_id(), serial, show, discovery)
    room.start()
    show(f"* you are {name}, on port {server.port}, log in {log_path}")
    show(HELP)

    chat(name, server, room)

    signal.signal(signal.SIGINT, signal.SIG_IGN)
    room.close()
    return 0
