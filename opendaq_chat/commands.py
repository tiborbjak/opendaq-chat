"""The commands that start with a slash. To add one, write a function here and put `@command` on it."""
from typing import Any, Callable, NamedTuple

from .core.history import MAX_SHOWN, History, describe_reaction
from .core.messages import Reaction
from .core.room import Room
from .core.server import Server
from .emojis import is_emoji, replace_names
from .plot import Plot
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
    plot: Plot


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


def is_count(text):
    return text.isdecimal() and len(text) < 10 and int(text) > 0


def hint():
    return "commands: " + ", ".join(command.usage for command in COMMANDS.values())


@command("/who", "list who is here")
def who(app, argument):
    app.screen.notice("here: " + ", ".join([f"{app.name} (you)", *app.room.names()]))


@command("/history [n]", f"show the last n messages, {MAX_SHOWN} by default")
def show_history(app, argument):
    if argument and not is_count(argument):
        app.screen.notice(f"not a number of messages: {argument}")
    elif entries := app.history.last(int(argument or MAX_SHOWN)):
        app.screen.history(entries)
    else:
        app.screen.notice("nothing has been said yet")


@command("/react <emoji> [n]", "react to the last or n-th last message from someone else, or take it back")
def react(app, argument):
    name, _, count = argument.partition(" ")
    emoji, count = replace_names(name), count.strip() or "1"
    if not is_emoji(emoji) or not is_count(count):
        app.screen.notice("usage: /react <emoji> [n], such as /react :tada: or /react 🎉 2")
        return
    entries = app.history.not_from(app.server.serial)
    if len(entries) < int(count):
        app.screen.notice("there aren't that many messages from someone else" if entries
                          else "there is no message from someone else yet")
        return
    entry = entries[-int(count)]
    mine = app.server.serial
    reaction = Reaction(emoji, entry.serial, entry.time, removed=mine in entry.reactions.get(emoji, ()))
    entry, changed = app.history.react(mine, reaction)
    if not changed:
        app.screen.notice("that message can't take more reactions")
        return
    app.server.send_reaction(reaction)
    app.screen.reaction(describe_reaction(app.name, reaction, entry), entry, rings=False)
    app.room.warn_if_alone()


@command("/connect <host[:port]>", "connect to a peer that discovery doesn't find")
def connect(app, argument):
    try:
        app.room.connect(argument)
    except ValueError as error:
        app.screen.notice(str(error))


@command("/sound", "switch the sound for new messages off or on")
def switch_sound(app, argument):
    app.screen.sound = not app.screen.sound
    app.screen.notice(f"sound is {'on' if app.screen.sound else 'off'}")


@command("/share [off]", "let others plot a simulated signal")
def share(app, argument):
    shared = app.server.shared_signal()
    if argument not in ("", "off"):
        app.screen.notice("only a simulated signal can be shared, with /share, and /share off stops it")
    elif argument and shared:
        app.server.unshare()
        app.screen.notice("no longer sharing")
    elif argument:
        app.screen.notice("you aren't sharing a signal")
    elif shared:
        app.screen.notice("you are already sharing a signal, /share off stops it")
    else:
        app.server.share()
        app.screen.notice(f"sharing a simulated signal, others can type /plot {app.name}")


@command("/plot <name|off>", "draw the signal that someone shares")
def plot(app, argument):
    if not app.screen.can_plot:
        app.screen.notice("a plot needs a terminal to draw in")
        return
    if argument == "off":
        if not app.plot.stop():
            app.screen.notice("there is no plot")
        return
    found = app.room.named(argument) + [app.server] * (argument == app.name)
    if not argument:
        app.screen.notice("type /plot and the name of someone who shares a signal")
    elif not found:
        app.screen.notice(f"nobody here is called {argument}")
    elif len(found) > 1:
        app.screen.notice(f"{len(found)} people here are called {argument}, so it isn't clear whom you mean")
    elif found[0] is not app.server and found[0].connection is None:
        app.screen.notice(f"you can't connect to {argument}, so you can't see their signals")
    elif not found[0].shared_signal():
        app.screen.notice(f"{argument} isn't sharing a signal")
    else:
        app.plot.start(argument, found[0])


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
