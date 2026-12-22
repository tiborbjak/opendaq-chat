# opendaq-chat

A message room for the terminal, built on [openDAQ](https://opendaq.com) for fun.
There is no server: everyone on the local network who runs it is in the same room.
Each peer is an openDAQ device, and its messages are the samples of a streamed signal.

**Anyone on the network can join, read everything and pick any name.** Nothing is encrypted.
That includes what was said before they came.

## Install

**The easy way:** clone this repository, open the folder in Claude Code or another coding agent, and ask "how do I run this?". It follows [AGENTS.md](AGENTS.md) and does the setup for you.

By hand on Linux; [AGENTS.md](AGENTS.md) has the Windows commands:

```bash
python3 -m venv .venv
.venv/bin/pip install <the openDAQ 3.50 wheel for your Python version>.whl
.venv/bin/pip install -e .
```

It needs Python 3.10 or newer and the openDAQ 3.50 release candidate, which calls itself 3.49.0rc.
The candidate isn't on PyPI, so install it from a local wheel file first.

## Use

```bash
.venv/bin/opendaq-chat --name ana
```

Type a line to send it to everyone in the room.

For an emoji, type `:` and part of its name, such as `:bic` for 💪. Tab picks the marked one, the arrow keys mark another and Esc closes the list. Enter sends the line as it is, unless you have moved the mark: then it picks, too.
A complete name like `:tada:` also turns into its emoji when you send the line.

When you join, you see up to 20 of the messages from before you came.
Each app keeps the last 200 messages in memory and passes them on to newcomers, so they are gone once everybody has left.
Earlier messages, and the line about a new reaction, show all reactions to the message as counts: `[13:40] bob: morning!  👍 2  🎉 1`.
Nobody can check what is passed on: a peer can make up earlier messages and reactions, also in someone else's name.

| Command | |
|---|---|
| `/who` | list who is here |
| `/history [n]` | show the last n messages, 20 by default |
| `/react <emoji> [n]` | react to the last message from someone else, or to the n-th last, such as `/react :tada: 2`; the same again takes it back |
| `/sound` | switch the sound for messages and reactions from others off or on |
| `/share [off]` | let others plot a simulated signal, or stop |
| `/plot <name\|off>` | draw the signal that someone shares below the prompt, or stop |
| `/connect <host[:port]>` | connect to a peer that discovery doesn't find |
| `/update` | get the newest version from the repository you cloned and restart |
| `/help` | explain the commands |
| `/quit` | leave (Ctrl+C and Ctrl+D also work) |

| Option | |
|---|---|
| `--port N` | serve on this port; by default the first free one from 7420 up |
| `--no-discovery` | don't look for peers and don't be found |
| `--no-sound` | start with the sound off |

A peer joins once you hear each other.
A connection only carries messages one way, from the peer you connect to, so without discovery both sides have to `/connect` to each other.
Until they do, the one who connected sees the other's messages, and `/who` marks the other with "can't hear you".

The sound is your terminal's bell, at most once every 2 seconds. Some terminals mute it or flash instead.

The first line the app prints names its log file.
When a peer has a newer version, the app says so. `/update` never touches your own changes: if they are in the way, it says so and does nothing.
Set `OPENDAQ_CHAT_ROOM` to any text to only meet peers that set the same one.

### Live signals

`/share` adds openDAQ's simulated device to your app, and everyone in the room is told. It is the only device that can be shared.
`/plot ana` then draws ana's signal on one line at the bottom of the terminal, while the chat goes on above it:

```
ana's AI0  ▁▁▂▂▃▄▅▆▆▇████▇▇▆▅▄▃▂▂▁▁▁▁▂▃▃▄▅▆▇▇███▇▇▆▅     3.38 V
```

It takes one value every tenth of a second, shows up to the last 6 seconds and scales them to their own range, so a fast signal looks jagged.
There is one plot at a time. It ends when the other one leaves or stops sharing.
Others can read the simulated device, but not change it.

## Test

```bash
.venv/bin/python -m unittest discover tests
```

The tests use ports 7430 to 7434. Set `OPENDAQ_CHAT_TEST_PORT` to start from another one.
