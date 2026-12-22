"""The commands that start with a slash. To add one, write a function here and put `@command` on it."""
from typing import Any, Callable, NamedTuple

from .room import Room
from .server import Server
from .ui import PlainScreen

LEAVE = "leave"
COMMANDS = {}


class App(NamedTuple):
    name: str
    screen: PlainScreen
    server: Server
    room: Room


class Command(NamedTuple):
    usage: str
    help: str
    handler: Callable[[App, str], Any]


def command(usage, help):
    """Registers a function that gets the app and the text after the command. It can return LEAVE to end the app."""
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


@command("/connect <host[:port]>", "connect to a peer that discovery doesn't find")
def connect(app, argument):
    try:
        app.room.connect(argument)
    except ValueError as error:
        app.screen.notice(str(error))


@command("/help", "explain the commands")
def show_help(app, argument):
    width = max(len(command.usage) for command in COMMANDS.values())
    for command in COMMANDS.values():
        app.screen.notice(f"{command.usage:{width}}  {command.help}")


@command("/quit", "leave")
def leave(app, argument):
    return LEAVE
