"""The commands that start with a slash. To add one, write a function here and put `@command` on it."""
from typing import Any, Callable, NamedTuple

from .history import MAX_SHOWN, History
from .room import Room
from .server import Server
from .ui import PlainScreen
from .update import UpdateFailed, update

LEAVE = "leave"
RESTART = "restart"
COMMANDS = {}


class App(NamedTuple):
    name: str
    screen: PlainScreen
    server: Server
    room: Room
    history: History
    commit: str | None


class Command(NamedTuple):
    usage: str
    help: str
    handler: Callable[[App, str], Any]


def command(usage, help):
    """Registers a function that gets the app and the text after the command. It can return LEAVE or RESTART."""
    def register(handler):
        COMMANDS[usage.split()[0]] = Command(usage, help, handler)
        return handler
    return register


def run_command(app, line):
    name, _, argument = line.partition(" ")
    if name in COMMANDS:
        return COMMANDS[name].handler(app, argument.strip())
    app.screen.notice(f"unknown command {name}, type /help to see them all")


def hint():
    return "commands: " + ", ".join(command.usage for command in COMMANDS.values())


@command("/who", "list who is here")
def who(app, argument):
    app.screen.notice("here: " + ", ".join([f"{app.name} (you)", *app.room.names()]))


@command("/history [n]", f"show the last n messages, {MAX_SHOWN} by default")
def show_history(app, argument):
    if argument and not (argument.isdecimal() and len(argument) < 10 and int(argument)):
        app.screen.notice(f"not a number of messages: {argument}")
    elif entries := app.history.last(int(argument or MAX_SHOWN)):
        app.screen.history(entries)
    else:
        app.screen.notice("nothing has been said yet")


@command("/connect <host[:port]>", "connect to a peer that discovery doesn't find")
def connect(app, argument):
    try:
        app.room.connect(argument)
    except ValueError as error:
        app.screen.notice(str(error))


@command("/update", "get the newest version and restart")
def update_app(app, argument):
    app.screen.notice("looking for an update")
    try:
        if update(app.commit):
            app.screen.notice("updated, restarting")
            return RESTART
        app.screen.notice("already up to date")
    except UpdateFailed as error:
        app.screen.notice(str(error))


@command("/help", "explain the commands")
def show_help(app, argument):
    width = max(len(command.usage) for command in COMMANDS.values())
    for command in COMMANDS.values():
        app.screen.notice(f"{command.usage:{width}}  {command.help}")


@command("/quit", "leave")
def leave(app, argument):
    return LEAVE
