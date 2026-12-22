"""The commands that start with a slash. To add one, write a function here and put `@command` on it."""
from typing import Any, Callable, NamedTuple

from .core import Chat
from .emojis import is_emoji, replace_names
from .events import Message, show_events
from .plot import Plot
from .ui import PlainScreen
from .update import UpdateFailed, update

LEAVE = "leave"
RESTART = "restart"
DEFAULT_COUNT = 20
COMMANDS = {}


class App(NamedTuple):
    screen: PlainScreen
    chat: Chat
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
    me, *others = app.chat.who()
    names = sorted(other["name"] if other["hears_me"] else f"{other['name']} (can't hear you)" for other in others)
    app.screen.notice("here: " + ", ".join([f"{me['name']} (you)", *names]))


@command("/history [n]", f"show the last n messages, {DEFAULT_COUNT} by default")
def show_history(app, argument):
    if argument and not is_count(argument):
        app.screen.notice(f"not a number of messages: {argument}")
    elif messages := app.chat.history(int(argument or DEFAULT_COUNT)):
        app.screen.history([Message(**message) for message in messages])
    else:
        app.screen.notice("nothing has been said yet")


@command("/react <emoji> [n]", "react to the last or n-th last message from someone else, or take it back")
def react(app, argument):
    name, _, count = argument.partition(" ")
    emoji, count = replace_names(name), count.strip() or "1"
    if not is_emoji(emoji) or not is_count(count):
        app.screen.notice("usage: /react <emoji> [n], such as /react :tada: or /react 🎉 2")
        return
    messages = app.chat.received()
    if len(messages) < int(count):
        app.screen.notice("there aren't that many messages from someone else" if messages
                          else "there is no message from someone else yet")
        return
    message = messages[-int(count)]
    if not app.chat.react(message["serial"], message["time"], emoji):
        app.screen.notice("that message can't take more reactions")


@command("/connect <host[:port]>", "connect to a peer that discovery doesn't find")
def connect(app, argument):
    if not app.chat.connect(argument):
        app.screen.notice(f"not a valid address: {argument}")


@command("/sound", "switch the sound for new messages off or on")
def switch_sound(app, argument):
    app.screen.sound = not app.screen.sound
    app.screen.notice(f"sound is {'on' if app.screen.sound else 'off'}")


@command("/share [off]", "let others plot a simulated signal")
def share(app, argument):
    sharing = app.chat.sharing
    if argument not in ("", "off"):
        app.screen.notice("only a simulated signal can be shared, with /share, and /share off stops it")
    elif argument and sharing:
        app.chat.share(False)
        app.screen.notice("no longer sharing")
    elif argument:
        app.screen.notice("you aren't sharing a signal")
    elif sharing:
        app.screen.notice("you are already sharing a signal, /share off stops it")
    else:
        app.chat.share(True)
        app.screen.notice(f"sharing a simulated signal, others can type /plot {app.chat.name}")


@command("/plot <name|off>", "draw the signal that someone shares")
def plot(app, argument):
    if not app.screen.can_plot:
        app.screen.notice("a plot needs a terminal to draw in")
        return
    if argument == "off":
        if not app.plot.stop():
            app.screen.notice("there is no plot")
        return
    found = [person for person in app.chat.who() if person["name"] == argument]
    if not argument:
        app.screen.notice("type /plot and the name of someone who shares a signal")
    elif not found:
        app.screen.notice(f"nobody here is called {argument}")
    elif len(found) > 1:
        app.screen.notice(f"{len(found)} people here are called {argument}, so it isn't clear whom you mean")
    elif not found[0]["connected"]:
        app.screen.notice(f"you can't connect to {argument}, so you can't see their signals")
    elif not found[0]["shares"]:
        app.screen.notice(f"{argument} isn't sharing a signal")
    else:
        app.plot.stop()
        # The end of the last one must not be taken for the end of this one.
        show_events(app)
        if not app.plot.start(argument, found[0]["serial"]):
            app.screen.notice(f"the plot of {argument}'s signal has ended")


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
