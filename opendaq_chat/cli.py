import argparse
import logging
import os
import signal
import sys
import tempfile
import uuid

import opendaq as daq

from .commands import RESTART, App, hint, run_command
from .core.history import History, message_key
from .core.messages import DEFAULT_PORT, fits
from .core.room import Room, client_instance
from .core.server import Server
from .core.view import View
from .emojis import replace_names
from .plot import Plot
from .text import clean, clean_name
from .ui import open_screen
from .update import current_version, restart

PORTS_TO_TRY = 20

log = logging.getLogger("opendaq_chat")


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


def handle_line(app, line):
    """Returns what a command returned to end the app, or None to go on."""
    line = clean(line).strip()
    if line.startswith("/"):
        return run_command(app, line)
    line = replace_names(line)
    if not fits(line):
        app.screen.notice("message too long, not sent")
    elif line:
        sent = app.server.send(line)
        app.screen.own_message(sent, app.name, line, message_key(app.server.serial, sent, line))
        app.room.warn_if_alone()


def chat(app):
    """Returns what the command that ended the app returned."""
    for line in app.screen.lines():
        try:
            if result := handle_line(app, line):
                return result
        except Exception:
            log.exception("could not handle the line")
            app.screen.notice("that didn't work, see the log")


def restart_arguments(arguments, fixed_port, port, sound):
    """Returns the arguments to start the app again with the same port and the sound on or off."""
    kept = [argument for argument in arguments if argument not in ("--sound", "--no-sound")]
    return kept + ([] if fixed_port else ["--port", str(port)]) + ["--sound" if sound else "--no-sound"]


def run():
    parser = argparse.ArgumentParser(prog="opendaq-chat", description="Chat with everyone on the local network.")
    parser.add_argument("--name", required=True, help="the name others see")
    parser.add_argument("--port", type=int, help=f"port to serve on (default: the first free one from {DEFAULT_PORT} up)")
    parser.add_argument("--no-discovery", action="store_true", help="only connect with /connect, and stay unlisted")
    parser.add_argument("--sound", action=argparse.BooleanOptionalAction, default=True,
                        help="ring the terminal's bell when a message arrives (default: on)")
    args = parser.parse_args()
    if args.port is not None and not 0 < args.port < 65536:
        parser.error("--port must be from 1 to 65535")
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(errors="replace")

    name = clean_name(args.name)
    serial = uuid.uuid4().hex
    discovery = not args.no_discovery
    ports = [args.port] if args.port else range(DEFAULT_PORT, DEFAULT_PORT + PORTS_TO_TRY)
    history = History()
    log_path, log_sink = open_log()
    try:
        server = Server(name, serial, room_id(), ports, discovery, history, log_sink)
    except RuntimeError as error:
        log.exception("could not start the server")
        where = f"port {args.port}" if args.port else f"any port from {ports[0]} to {ports[-1]}"
        sys.exit(f"opendaq-chat: can't serve on {where}: {clean(str(error))}")
    commit, version = current_version()
    result = None
    with open_screen(args.sound, history.counts) as screen:
        room = Room(client_instance(log_sink), room_id(), serial, screen, server.send_hears, discovery, history,
                    version, server)
        plot = Plot(screen)
        app = App(name, screen, server, room, history, commit, plot)
        view = View(app, handle_line)
        try:
            screen.notice(f"you are {name}, on port {server.port}, log in {log_path}")
            screen.notice(hint())
            view.start()
            room.start()
            result = chat(app)
        except KeyboardInterrupt:
            pass
        finally:
            signal.signal(signal.SIGINT, signal.SIG_IGN)
            view.close()
            plot.stop()
            room.close()
    if result == RESTART:
        room.disconnect()
        server.stop()
        return restart(restart_arguments(sys.argv[1:], args.port, server.port, screen.sound))
    return 0
