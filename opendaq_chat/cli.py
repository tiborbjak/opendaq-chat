import argparse
import logging
import os
import signal
import sys
import tempfile
import threading

from .commands import RESTART, App, hint, run_command
from .core import DEFAULT_PORT, Chat
from .emojis import replace_names
from .events import follow, show_events
from .plot import Plot
from .text import clean, reaction_counts
from .ui import open_screen
from .update import current_version, restart

PORTS_TO_TRY = 20

log = logging.getLogger("opendaq_chat")


def open_log():
    """Returns the path of a new log file that the app writes to, as the core and openDAQ then do, too."""
    file, path = tempfile.mkstemp(prefix="opendaq-chat-", suffix=".log")
    os.close(file)
    logging.basicConfig(filename=path, encoding="utf-8", format="[%(asctime)s] [%(name)s] [%(levelname)s] %(message)s")
    return path


def handle_line(app, line):
    """Returns what a command returned to end the app, or None to go on."""
    line = clean(line).strip()
    result = None
    if line.startswith("/"):
        result = run_command(app, line)
    elif line and not app.chat.send(replace_names(line)):
        app.screen.notice("message too long, not sent")
    show_events(app)
    return result


def read_lines(app):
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

    ports = [args.port] if args.port else range(DEFAULT_PORT, DEFAULT_PORT + PORTS_TO_TRY)
    log_path = open_log()
    commit, version = current_version()
    try:
        chat = Chat(args.name, os.environ.get("OPENDAQ_CHAT_ROOM", ""), ports, not args.no_discovery, version or 0,
                    log_path)
    except RuntimeError as error:
        log.exception("could not start the server")
        where = f"port {args.port}" if args.port else f"any port from {ports[0]} to {ports[-1]}"
        sys.exit(f"opendaq-chat: can't serve on {where}: {clean(str(error))}")

    def counts(key, default=""):
        reactions = key and chat.reactions(*key[:2])
        return default if reactions is None else reaction_counts(reactions)

    result = None
    with open_screen(args.sound, counts) as screen:
        app = App(screen, chat, commit, Plot(screen, chat))
        try:
            chat.start()
            screen.notice(f"you are {chat.name}, on port {chat.port}, log in {log_path}")
            screen.notice(hint())
            threading.Thread(target=follow, args=(app,), daemon=True).start()
            result = read_lines(app)
        except KeyboardInterrupt:
            pass
        finally:
            signal.signal(signal.SIGINT, signal.SIG_IGN)
            app.plot.stop()
            chat.close()
            show_events(app)
    if result == RESTART:
        chat.disconnect()
        return restart(restart_arguments(sys.argv[1:], args.port, chat.port, screen.sound))
    return 0
