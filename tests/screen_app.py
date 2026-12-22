"""Shows a TerminalScreen without openDAQ, and runs the Python lines that arrive in the pipe given as argument."""
import sys
import threading
from datetime import datetime

from opendaq_chat.core.history import History, describe_reaction, message_key
from opendaq_chat.core.messages import Reaction
from opendaq_chat.ui import open_screen

START = datetime.now().replace(hour=13, minute=40, second=0, microsecond=0)
history = History()


def say(n, text, name="bob"):
    """Shows the message as if it had just arrived. The number tells it from others."""
    sent = START.replace(microsecond=n)
    history.add(name, name, sent, text)
    screen.message(sent, name, text, message_key(name, sent, text))


def say_reacted(n, text):
    """Shows a message that somebody has already reacted to, before the screen is told about that."""
    sent = START.replace(microsecond=n)
    history.add("bob", "bob", sent, text)
    history.react("cyn", Reaction("👍", "bob", sent.timestamp()))
    screen.message(sent, "bob", text, message_key("bob", sent, text))


def react(n, emoji="👍", who="cyn", removed=False, name="bob"):
    reaction = Reaction(emoji, name, START.replace(microsecond=n).timestamp(), removed)
    entry, _ = history.react(who, reaction)
    screen.reaction(describe_reaction(who, reaction, entry), entry, rings=False)


def in_threads(function, count):
    threads = [threading.Thread(target=function, args=(n,)) for n in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


def follow(path):
    with open(path, encoding="utf-8") as pipe:
        for line in pipe:
            exec(line, globals())


print("before the app")
with open_screen(False, history.counts) as screen:
    threading.Thread(target=follow, args=sys.argv[1:], daemon=True).start()
    for line in screen.lines():
        exec(line, globals())
