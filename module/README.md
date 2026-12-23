# The chat as an openDAQ module

A function block, `OpenDAQChat`, that joins a room and chats with the app and with other modules.
It can't do yet what isn't listed here. Peers see it as an older version of the app without `Deliver`.

| | |
|---|---|
| Config | `Name`, `Room`, `Port` (0 for the first free one from 7420 up), `Discovery`, `LogFile` |
| Read-only properties | `UserName`, `Serial`, `Port` |
| `Send(Text)` | false if the text is empty or too long, or if 100 are waiting |
| `Connect(Address)` | false if malformed or if 100 are waiting; the rest comes as the event `connection` |
| `React(Serial, Time, Emoji)` | reacts to the message of this author and time, or takes the same reaction back; false if that isn't possible or if 100 are waiting |
| `Who()` | a JSON list of the people, me first |
| `History(Count)` | a JSON list of the last messages, by time, of the 200 that are kept |
| Signal `events` | one JSON string for each `message`, `reaction`, `joined`, `left`, `connection` and `history_merged`, as in [AGENTS.md](../AGENTS.md) |

After connecting to a peer, it fetches the messages from before, and passes on its own to those who come later.
Removing the function block then can take up to 10 seconds, until the peer answers or openDAQ gives up.

Up to 1000 events wait until a reader is connected. `tests/chat_host.py` shows how a frontend uses it.
**Remove the function block before the process ends.** openDAQ can crash when an instance is still alive then.

## Emoji

A reaction has to be one of the emoji in the Python package `emoji`, as in the app. `src/emojis.h` holds that table, which adds
70 kB to the module. A test fails when it differs from the installed package. This updates it:

```bash
.venv/bin/python module/tools/make_emojis.py
```

## Build and test

It needs openDAQ's SDK package from the same commit as the Python wheel. On Linux it doesn't have to be installed:

```bash
dpkg-deb -x opendaq-3.49.0-53a33d5-x86_64-linux-gcc-15-release.deb sdk
cmake -S module -B module/build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_PREFIX_PATH=$PWD/sdk/opt/opendaq
ninja -C module/build
PYTHONPATH=$PWD .venv/bin/python -m unittest discover module/tests
```

## On GitHub

The workflow *Module* builds and tests on Linux and Windows when someone starts it. openDAQ's CI deletes its packages after a
week, so it takes them from a release in this repository, which has to be made once, from the folder with the four files:

```bash
gh release create opendaq-3.49.0rc-53a33d5 --prerelease --notes "openDAQ's packages from its CI run 51015329094" \
    opendaq-3.49.0-53a33d5-x86_64-linux-gcc-15-release.deb opendaq-3.49.0rc-cp314-cp314-manylinux_2_28_x86_64.whl \
    opendaq-3.49.0-53a33d5-x86_64-windows-msvc-143-release.exe opendaq-3.49.0rc-cp312-cp312-win_amd64.whl
```
