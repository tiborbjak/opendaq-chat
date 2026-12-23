# AGENTS.md

`opendaq-chat` is a small peer-to-peer message room for the terminal, in Python on openDAQ.
There are two parts here: how to get it running for someone, and rules for changing the code.

# Getting it running for the user

When the user asks how to run this, do the setup for them and leave only the chatting to them.
The app itself is quick to install. The hard part is openDAQ: it needs the **3.50 release candidate with Python bindings**, which is not on PyPI.

- **Ask before you** download openDAQ (up to 460 MB), install Python or system packages, change a firewall, or change anything outside this folder.
- Put everything in a `.venv` in this folder. Never install into or upgrade an environment the user already has.
- When you start the app yourself, set `OPENDAQ_CHAT_ROOM` to a random value, so you don't show up in the real room.

Commands are given for Linux and macOS, and for Windows in PowerShell.
The app has been run on Linux x86_64, and a user has confirmed that it also works on Windows. Nobody has tried it on macOS yet. If the user is on macOS or another system, tell them that they are the first to try it there. If something breaks, write them a short report to pass on: the system, the Python and openDAQ versions, the error and the app's log.

## 1. Find Python and openDAQ

See which Python versions are installed: `py -0p` on Windows (or `python --version` without the launcher), `ls /usr/bin/python3*` and `python3 --version` elsewhere. The app needs **3.10 or newer**.

Then ask: "Do you already have openDAQ 3.50 with Python bindings, as a wheel, in a Python environment or as a source build? If so, where?"
If they don't know, offer to look. Search this folder and their usual project and download folders, not the whole disk.

| Look for | It is |
|---|---|
| `opendaq-*.whl` | a wheel |
| `opendaq-*.dist-info` in a `site-packages` folder | an installed package |
| `opendaq.cp*.pyd` (Windows) or `opendaq.cpython-*.so` in a `build/.../bin` folder | a source build with Python bindings |

**The version must be 3.49.0rc or newer.** The 3.50 candidate calls itself `3.49.0rc` (pip also writes `3.49.0rc0`), and `3.51.0dev` is newer still.
Anything older doesn't work, including 3.40.x from PyPI and `3.41.0dev` builds. Don't lower the requirement in `pyproject.toml` to get around this.
The version is in the wheel's file name, in the name of the `dist-info` folder, or in `opendaq_version` at the root of the source tree.

**It only works with the Python version it was made for:** `cp312` or `cpython-312` means Python 3.12.
If several match, take the newest openDAQ, then the newest Python. If none matches an installed Python, get a wheel for one that is installed, or offer to install the matching Python.

## 2. If there is no openDAQ 3.50, download it

First check whether 3.50 has been released: `pip index versions opendaq --pre`. If it lists 3.49.0rc0 or newer, `pip install --pre opendaq` replaces the wheel in step 3.

Otherwise get the wheels from openDAQ's CI. Each download holds one wheel per Python version, 3.9 to 3.15. Tell the user the size and ask first.

```
gh run download 51015329094 -R openDAQ/openDAQ -n opendaq-3.49.0rc-python-wheels-<platform> -D wheels
```

`<platform>` is `windows` (232 MB), `linux-x86_64`, `linux-arm64` or `macos-x86_64` (about 440 MB).
For Apple silicon, use run `51015674405` and the name `opendaq-3.51.0-7f8ad87-python-wheels-macos-arm64`, a newer build from `main`.

- **No GitHub CLI, or not signed in** (`gh auth status`): the user can download the same file in a browser, signed in to GitHub, under *Artifacts* on https://github.com/openDAQ/openDAQ/actions/runs/51015329094. Or offer to install `gh` (`winget install GitHub.cli`); the user then runs `gh auth login` themselves.
- **After 2026-12-29** these files have expired. Take the newest successful run instead, and look up what its wheels are called:
  ```
  gh run list -R openDAQ/openDAQ --workflow "Build openDAQ packages" --status success --limit 5
  gh api "repos/openDAQ/openDAQ/actions/runs/<id>/artifacts?per_page=100" --jq ".artifacts[].name"
  ```

## 3. Create the environment and install

With a wheel, using the Python version that matches it (3.12 here):

```bash
python3.12 -m venv .venv
.venv/bin/pip install path/to/opendaq-3.49.0rc-cp312-cp312-<platform>.whl
.venv/bin/pip install -e .
.venv/bin/python -c "import opendaq; print(opendaq.__version__)"
.venv/bin/python -m unittest discover tests
```
```powershell
py -3.12 -m venv .venv
.venv\Scripts\pip install path\to\opendaq-3.49.0rc-cp312-cp312-win_amd64.whl
.venv\Scripts\pip install -e .
.venv\Scripts\python -c "import opendaq; print(opendaq.__version__)"
.venv\Scripts\python -m unittest discover tests
```

pip also downloads about 20 MB from PyPI. On Debian and Ubuntu, `venv` may need the `python3-venv` package.
The tests take about a minute and start real peers on this machine, in a private room. On Windows, some are skipped, and **Windows Firewall may ask** whether Python may use the network. Tell the user before you run them, and that they should allow it for private networks.

If openDAQ isn't a wheel yet, do one of these instead of the first `pip install`:

- **Installed in another environment:** copy the `opendaq` and `opendaq-<version>.dist-info` folders from its `site-packages` into the one in `.venv`, then `pip install numpy`. The package is self-contained.
- **A source build:** make a wheel with openDAQ's own script and install that. `--build-dir` is the folder that contains `bin`; on Windows, pass `--lib-dir` too if the files are in a subfolder such as `bin\Release`. The build must include the native streaming client and server modules.
  ```bash
  .venv/bin/pip install pybind11-stubgen numpy
  PATH="$PWD/.venv/bin:$PATH" .venv/bin/python <openDAQ>/bindings/python/package/build_pip.py --build-dir <openDAQ>/build/<...> --stage-dir "$PWD/.opendaq-wheel/packages"
  ```
  ```powershell
  .venv\Scripts\pip install pybind11-stubgen numpy
  $env:PATH = "$PWD\.venv\Scripts;$env:PATH"
  .venv\Scripts\python <openDAQ>\bindings\python\package\build_pip.py --build-dir <openDAQ>\build\<...> --stage-dir "$PWD\.opendaq-wheel\packages"
  ```

## 4. Hand over

The app is interactive, so the user runs it in their own terminal. On Windows, that should be Windows Terminal.
Ask what name they want, and give them the command with the **full path**, so it works from any folder:

```bash
/full/path/to/opendaq-chat/.venv/bin/opendaq-chat --name <name>
```
```powershell
& "C:\full\path\to\opendaq-chat\.venv\Scripts\opendaq-chat.exe" --name <name>
```

Tell them:
- Everyone on the same local network who runs it is in the same room.
- To try it alone, open a second terminal and use another name. **On Windows, also give the second one `--port 7421`**, because openDAQ doesn't notice there that the first one already uses the port.
- `* ana joined` appears a few seconds after ana starts. She also sees up to 20 of the messages sent before that.
- **Anyone on the network can join, read everything, also what was said before they came, and pick any name.** Nothing is encrypted.
- `/who` lists who is here and `/quit` leaves.
- `/update` gets the newest version and restarts the app. It needs this folder to be a git clone.
- If they move the folder, `.venv` has to be made again.

## If something goes wrong

- **`import opendaq` fails on Windows with `DLL load failed`:** the Microsoft Visual C++ Redistributable (x64) is probably missing or too old. Ask, then install the current one: `winget install Microsoft.VCRedist.2015+.x64`.
- **The others don't show up:** both sides need the same version of the app and the same network, not a guest network or a VPN. On Windows, check that the firewall allows this `.venv`'s Python on the current network type; macOS may ask for access to the local network. Multicast (mDNS, UDP port 5353) is often blocked. Then one side runs `/connect <the other's address>`. If one of them has a firewall, that is the side to run it on.
- **`/connect` fails too, or the app says that it found a peer but can't connect:** a firewall on the other computer is probably blocking the TCP port in its app's first line, 7420 by default. That only matters if the other side can't connect either: both need the newest version (`/update`), and then the blocked side can try `/connect <address>`. If both are blocked, open the port on one of them, as below for Windows.
- **The app freezes for about 10 seconds while someone joins:** a known openDAQ bug, when two peers fetch each other's history at the same moment. It recovers by itself.
- **Anything else:** the first line the app prints names its log file. These lines in it are harmless: module version, branch or commit "mismatches", `Address already in use` when the app then moves on to the next port, and `Connection refused` when somebody leaves.

### Windows Firewall blocks the port

Do this only for the computer that can't be reached. **On a managed computer, IT decides**, so send the user there instead.

1. From the other computer, while the app runs on this one: `Test-NetConnection <address> -Port 7420`. `TcpTestSucceeded : False` means that it is blocked.
2. Look for block rules for this Python. Cancelling Windows' question about the network leaves some, and they win over any allow rule. The base Python is the one to look for, not the one in `.venv`:
   ```powershell
   $python = .venv\Scripts\python -c "import sys; print(sys._base_executable)"
   Get-NetFirewallApplicationFilter -Program $python | Get-NetFirewallRule | Where-Object { $_.Action -eq "Block" -and $_.Direction -eq "Inbound" }
   ```
   If the user agrees, remove them in an elevated PowerShell by adding `| Remove-NetFirewallRule` to the last line.
3. Tell the user that **the chat has no login and no encryption, so anyone who can reach the port can join**. If they still want it, they run this in an elevated PowerShell, with the port from the app's first line:
   ```powershell
   New-NetFirewallRule -DisplayName "opendaq-chat" -Direction Inbound -Protocol TCP -LocalPort 7420 -RemoteAddress LocalSubnet -Action Allow
   ```
   This takes it back: `Remove-NetFirewallRule -DisplayName "opendaq-chat"`.

# Changing the code

- **Target openDAQ 3.50 only, and don't work around its bugs.** Use the API as intended. If openDAQ misbehaves, report it with a small reproduction and don't loosen a test to hide it.
- **Never connect to a device that isn't a chat peer.** There may be real measurement devices on the network. Discovery connects only to devices whose manufacturer is exactly the room's id. Never loosen that check, not even for a test. The only exception is the simulated device (`daqref://device0`) that `/share` runs inside the app's own process.
- Peers may only read my device and call its functions. The permissions in `core/server.py` also keep them from making it connect to other devices.
- `/plot` finds a shared signal in the peer's device tree, not through a message, so it also works for someone who joins later.
- **Tests and experiments always use a random `OPENDAQ_CHAT_ROOM`**, so they stay out of the real room.
- **The app never changes a firewall.**
- **Everything a peer sends is untrusted.** Validate it, and clean it before it reaches the terminal or the log.
- **3.50 allows only one thread at a time to send on a signal**, so all sending goes through the lock in `core/server.py`.
- Each app runs two openDAQ instances, one that serves my `outbox` and one that connects to the peers. With one instance, peers would see each other nested in my device tree.
- On Windows, openDAQ can serve on a port that is already taken, so the app can't move on to the next one there. The two tests for that are skipped.
- Messages are JSON in `UInt8` packets, because the Python bindings can't create string packets.
- Peers fetch the messages from before they came by calling the function property `History` of the root device. `core/history.py` merges them and doesn't need openDAQ.
- `Chat`, `Send` and `Who` on the root device are for clients that aren't chat apps, such as openDAQ's GUI. `core/view.py` posts and updates in its own thread, because openDAQ's threads call `Send`. `History` is hidden there, but peers still find it.
- "Joined" means both sides hear each other. Peers tell each other whom they hear with `{"hears": [serials]}`.
- A connection carries messages from the device to the client. If a peer doesn't connect to me within 3 seconds after I connected to it, I deliver my messages by calling the function property `Deliver` of its device, until it does connect. Its `hears` says so: `delivering` lists the peers it has no connection to. Messages are numbered, so one that comes both ways is shown once.
- Never let two peers deliver to each other: calling a remote function from Python blocks the whole app until the answer comes, so both would freeze for 10 seconds.
- A property that peers write doesn't work as a way in: the permissions forbid it, so that peers can't change my device.
- A reaction names its message by the author's serial and time, and each receiver quotes its own copy. Taking it back is a message of its own (`took_back`), not a second reaction.
- Only `TerminalScreen` writes to the terminal, and it remembers its last lines to change a message in place. It must know for certain which rows they take; otherwise it prints a separate line.
- `tests/test_inline.py` checks what GNU screen shows, and is skipped where `screen` isn't installed.
- **To add a command**, write a function in `commands.py` and put `@command(usage, help)` on it. The start-up hint and `/help` pick it up; add it to the table in `README.md` too.
- **Never run `/update` against the real origin from a test.** `tests/test_update.py` uses a local one and a fake pip.
- A peer's version is the number of commits in its clone, sent along with `hears`.
- On Windows, `/update` runs the new app as a child process, because there is no real exec. Nobody has tried that yet.
- **The frontend uses nothing of `opendaq_chat/core/` but its interface**, described below, and never imports `opendaq`. The core knows nothing about the terminal, commands or the wording of notices. Both may use `text.py` and `emojis.py`. `tests/test_core.py` checks the imports.
- Names like `:tada:` become emoji in the frontend. The one exception is `Send`, in `core/view.py`, because no frontend sees that text before the peers do.
- Two cores in one Python process block each other as soon as one calls a function of the other, so tests run each in a process of its own.
- `module/` has the start of the core as an openDAQ module in C++. Its README says what works and how to build it. Its `history.cpp` has to merge as `core/history.py` does; its tests compare the two. Its emoji come from the package `emoji` too, through `module/tools/make_emojis.py`, and its property `Chat` looks as in `core/view.py`.
- Keep it small. Comments only say what the code can't.
- Commit messages are one line, without agent attribution. Never push.

## The interface of the core

`Chat` in `opendaq_chat/core/chat.py` is one user in a room. The core is meant to become an openDAQ module, so all arguments, results and events are only numbers, strings and booleans, or lists and dicts of them.
A message is a dict with the `serial` and `name` of its author, `time`, `text` and `reactions`, a count for each emoji. The serial and the time identify it.

| Call or state | Does or returns | In the module |
|---|---|---|
| `Chat(name, room, ports, discovery, version, log_path)` | serves on the first free port, or raises RuntimeError | creates the component, with these as its config |
| `start()` | looks for peers and offers the chat to other clients | part of adding it |
| `close()` | leaves the room | part of removing it |
| `disconnect()` | then drops the connections and frees the port | part of removing it |
| `name`, `serial`, `port` | | read-only properties |
| `sharing`, `share(on)` | whether I share the simulated signal, and changing that | a boolean property |
| `send(text)` | false if it is empty or too long | function property |
| `react(serial, time, emoji)` | reacts, or takes the same reaction back; false if that isn't possible | function property |
| `connect(address)` | false if malformed; the rest comes as the event `connection` | function property |
| `who()` | a dict per person, me first: `serial`, `name`, `me`, `hears_me`, `connected`, `shares` (the signal's name or "") | function property |
| `history(count)` | the last messages by time | function property |
| `received()` | those from others in the order they arrived | function property |
| `reactions(serial, time)` | the counts as they are now, or None | function property |
| `watch(serial)` | starts to read this person's signal and returns its name; "" stops | function property, or the shared signal itself |
| `read_watched()` | the last `value` and its `unit`, or {} if there is no new one | function property, or a reader in the frontend |
| `wait_for_events()`, `read_events()` | waits for events, false once closed; returns those since the last time | a reader of the signal below |

In the module, the events would be a signal with one JSON string for each. Here, each is a dict with its name as `event`:

| Event | Contents |
|---|---|
| `message` | `message`, `own`, `alone` (nobody hears me) |
| `reaction` | `serial`, `name`, `emoji`, `removed`, `message` ({} if it isn't known), `own`, `alone` |
| `joined`, `left` | `serial`, `name` |
| `sharing_started`, `sharing_stopped` | `serial`, `name`, `signal` |
| `watching_stopped` | `serial`, `name`, `reason`: `left`, `stopped_sharing`, `changed` or `not_plain_numbers`; `read_watched` is what notices it |
| `newer_version` | `serial`, `name`, `version` |
| `peer_unreachable` | `host`, `port` |
| `connection` | `address`, `name`, `result`: `connected`, `connected_one_way`, `already_connected`, `myself`, `not_a_peer` or `failed` |
| `history_merged` | `messages` that weren't known, by time |

The core never calls the frontend. Events wait until the frontend reads them, in whichever thread it likes, so a slow one can't block the threads that serve the peers. The app reads them in a thread of its own, and after each line that was typed, so what the line caused is shown before the next prompt.

## Running tests side by side

`OPENDAQ_CHAT_TEST_PORT` moves the ports the tests use, so several runs can go side by side.
