"""Runs /update in clones of a local origin that holds a copy of the app. pip is a fake that only takes notes."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from opendaq_chat import update
from test_app import PORT, TIMEOUT, WINDOWS, Peer, Process, Viewer

REPOSITORY = Path(__file__).resolve().parents[1]
GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
FAKE_PIP = """import os, pathlib, sys
pathlib.Path(__file__).with_name("pip.txt").write_text(" ".join(sys.argv[1:]))
sys.stdin.read()  # hangs unless it is closed
sys.exit(os.environ.get("FAKE_PIP_ERROR") or None)
"""
# Makes `emoji` look missing until the fake pip has installed it.
HIDE_EMOJI = """import os, pathlib, sys
if not pathlib.Path(__file__).with_name("installed").exists():
    sys.modules["emoji"] = None
"""
NEW_COMMAND = """

@command("/new", "only in the new version")
def new(app, argument):
    app.screen.notice(f"new code in {__file__}")
"""
STATE_COMMAND = """

@command("/state", "what the process was given")
def state(app, argument):
    import os, sys
    descriptors = len(os.listdir("/dev/fd")) if os.path.isdir("/dev/fd") else 0
    app.screen.notice(f"{descriptors} open, {sys.argv[1:]}")
"""
# Like the installed script, it doesn't look for modules in the current folder.
LAUNCHER = f"""import sys
from opendaq_chat.core import messages
messages.DEFAULT_PORT = {PORT}
from opendaq_chat.__main__ import main
sys.exit(main())
"""


def git(folder, *args):
    subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test", *args], cwd=folder, check=True,
                   capture_output=True, timeout=TIMEOUT, env={**os.environ, **GIT_ENV})


class UpdateTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        (self.folder / "fake").mkdir()
        (self.folder / "fake" / "pip.py").write_text(FAKE_PIP)
        self.source = self.folder / "source"
        self.copy_app(self.source)
        git(self.source, "init", "-b", "main")
        git(self.source, "add", ".")
        git(self.source, "commit", "-m", "old")
        git(self.folder, "clone", "--bare", "source", "origin.git")
        git(self.source, "remote", "add", "origin", "../origin.git")

    def copy_app(self, folder):
        shutil.copytree(REPOSITORY / "opendaq_chat", folder / "opendaq_chat",
                        ignore=shutil.ignore_patterns("__pycache__"))
        for file in ("pyproject.toml", ".gitignore"):
            shutil.copy(REPOSITORY / file, folder)

    def clone(self, name):
        git(self.folder, "clone", "origin.git", name)
        return self.folder / name

    def publish(self, file="opendaq_chat/commands.py", text=NEW_COMMAND):
        with open(self.source / file, "a") as target:
            target.write(text)
        git(self.source, "commit", "-am", "new")
        git(self.source, "push", "origin", "main")

    def start(self, name, port, folder, *args, kind=Peer, **env):
        # The working directory comes first on the path, so it must not be this repository.
        path = os.pathsep.join([str(folder), str(self.folder / "fake")])
        peer = kind(self, name, port, *args, cwd=self.folder, PYTHONPATH=path, **GIT_ENV, **env)
        peer.expect(r"\* commands: .*")
        return peer

    def expect_still_running(self, peer):
        peer.send("/who")
        peer.expect(r"\* here: ana \(you\)")
        self.assertEqual(sum("you are" in line for line in peer.lines), 1, peer.lines)
        peer.send("/quit")
        self.assertEqual(peer.exit_code(), 0, peer.lines)

    def pip_arguments(self):
        file = self.folder / "fake" / "pip.txt"
        return file.read_text() if file.exists() else None

    def test_updates_and_rejoins(self):
        ana_clone = self.clone("ana")
        ana, bob = self.start("ana", PORT, ana_clone), self.start("bob", PORT + 1, self.clone("bob"))
        for peer, other in ((ana, "bob"), (bob, "ana")):
            peer.expect(rf"\* {other} joined")
        ana.send("ana before")
        bob.expect(r"\[\d\d:\d\d\] ana: ana before")
        bob.send("bob before")
        ana.expect(r"\[\d\d:\d\d\] bob: bob before")
        ana.send("/new")
        ana.expect(r"\* unknown command /new, .*")
        self.publish()

        ana.send("/update")
        ana.expect(r"\* updated, restarting")
        ana.expect(rf"\* you are ana, on port {PORT}, .*", count=2)
        bob.expect(r"\* ana left")
        bob.expect(r"\* ana joined", count=2)
        bob.expect(r"\* ana has a newer version, type /update to get it")
        ana.expect(r"\* bob joined", count=2)
        ana.expect(r"\[\d\d:\d\d\] ana: ana before")
        ana.expect(r"\[\d\d:\d\d\] bob: bob before", count=2)
        ana.send("/new")
        ana.expect(r"\* new code in " + re.escape(str(ana_clone / "opendaq_chat" / "commands.py")))
        ana.send("hello from the new version")
        bob.expect(r"\[\d\d:\d\d\] ana: hello from the new version")
        bob.send("hello from the old version")
        ana.expect(r"\[\d\d:\d\d\] bob: hello from the old version")
        self.assertFalse([line for line in ana.lines if "newer version" in line], ana.lines)
        self.assertIsNone(self.pip_arguments())

        ana.send("/update")
        ana.expect(r"\* already up to date")
        if WINDOWS:
            ana.send("/quit")
        else:
            ana.interrupt()
        self.assertEqual(ana.exit_code(), 0, ana.lines)
        bob.send("/quit")
        self.assertEqual(bob.exit_code(), 0, bob.lines)

    def test_updates_while_a_client_shows_the_chat(self):
        ana = self.start("ana", PORT, self.clone("ana"))
        viewer = Viewer(self, PORT)
        viewer.expect("Who: ana")
        self.publish()
        ana.send("/update")
        ana.expect(rf"\* you are ana, on port {PORT}, .*", count=2)
        viewer.kill()
        viewer = Viewer(self, PORT)
        viewer.send("hello")
        viewer.expect(r"chat: \[\d\d:\d\d\] ana: hello")
        ana.send("/quit")
        self.assertEqual(ana.exit_code(), 0, ana.lines)

    @unittest.skipIf(WINDOWS, "needs a Unix terminal")
    def test_updates_while_sharing_and_plotting(self):
        from test_terminal import TerminalPeer

        bob = self.start("bob", PORT + 1, self.clone("bob"))
        ana = self.start("ana", PORT, self.clone("ana"), kind=TerminalPeer)
        bob.send("/share")
        ana.expect("bob is sharing AI0")
        ana.type("/share\r")
        bob.expect(r"\* ana is sharing AI0.*")
        ana.type("/plot bob\r")
        ana.expect_screen("bob's AI0 +[▁▂▃▄▅▆▇█]{3}")
        self.publish()
        ana.output = ""
        ana.type("/update\r")
        ana.expect(rf"(?s)updated, restarting.*you are ana, on port {PORT}.*bob is sharing AI0")
        bob.expect(r"\* ana joined", count=2)
        ana.type("/share off\r")
        ana.expect("you aren't sharing a signal")
        ana.type("/quit\r")
        self.assertEqual(ana.exit_code(), 0, ana.output)
        bob.send("/quit")
        self.assertEqual(bob.exit_code(), 0, bob.lines)

    def test_restart_keeps_port_and_arguments_and_inherits_nothing(self):
        self.publish(text=STATE_COMMAND)
        clone = self.clone("ana")
        self.publish()
        launcher = self.folder / "bin" / "launcher.py"
        launcher.parent.mkdir()
        launcher.write_text(LAUNCHER)
        (self.folder / "json.py").write_text("raise SystemExit('the wrong json')")
        path = os.pathsep.join([str(clone), str(self.folder / "fake")])
        ana = Process(self, str(launcher), "--name", "ana", "--no-discovery", cwd=self.folder, PYTHONPATH=path,
                      **GIT_ENV)
        ana.expect(rf"\* you are ana, on port {PORT}, .*")
        ana.send("/state")
        ana.expect(r"\* \d+ open, .*")
        ana.send("/sound")
        ana.expect(r"\* sound is off")
        ana.send("/update")
        ana.expect(rf"\* you are ana, on port {PORT}, .*", count=2)
        ana.send("/state")
        ana.expect(r"\* \d+ open, .*", count=2)
        ana.send("/sound")
        ana.expect(r"\* sound is on")
        before, after = [re.fullmatch(r"\* (\d+) open, (.*)", line).groups() for line in ana.lines if " open, " in line]
        self.assertEqual(after[1], str(["--name", "ana", "--no-discovery", "--port", str(PORT), "--no-sound"]))
        self.assertEqual(after[0], before[0])
        ana.send("/quit")
        self.assertEqual(ana.exit_code(), 0, ana.lines)

    def test_broken_version_is_not_started(self):
        ana = self.start("ana", PORT, self.clone("ana"), "--no-discovery")
        self.publish(text="\n<<<<<<< not Python\n")
        ana.send("/update")
        ana.expect(r"\* updated, but the new version doesn't start, see the log\. This one keeps running")
        self.expect_still_running(ana)

    def test_git_never_prompts(self):
        code, output = update.git("-c", "alias.settings=!env", "settings")
        self.assertEqual(code, 0, output)
        self.assertIn("GIT_TERMINAL_PROMPT=0\n", output)
        self.assertRegex(output, r"GIT_SSH_COMMAND=.* -o BatchMode=yes\n")

    def test_changed_dependencies_are_installed(self):
        clone = self.clone("ana")
        for error, printed in (("no network", r"\* updated, but could not install it\. Quit, run this and .*"),
                               ("", r"\* updated, restarting")):
            with self.subTest(error=error):
                ana = self.start("ana", PORT, clone, "--no-discovery", FAKE_PIP_ERROR=error)
                self.publish("pyproject.toml", "\n# changed\n")
                ana.send("/update")
                ana.expect(printed)
                self.assertEqual(self.pip_arguments(), f"install -e {clone}")
                if error:
                    self.assertTrue(ana.lines[-1].endswith(f" -m pip install -e {clone}"), ana.lines)
                    self.expect_still_running(ana)
                else:
                    ana.expect(r"\* you are ana, .*", count=2)
                    ana.send("/quit")
                    self.assertEqual(ana.exit_code(), 0, ana.lines)

    def test_missing_package(self):
        clone = self.clone("ana")
        ana = self.start("ana", PORT, clone, "--no-discovery")
        fake = self.folder / "fake"
        (fake / "sitecustomize.py").write_text(HIDE_EMOJI)
        self.publish()
        ana.send("/update")
        ana.expect(r"\* updated, but the new version doesn't start, see the log\. This one keeps running")
        self.expect_still_running(ana)

        path = os.pathsep.join([str(clone), str(fake)])
        ana = Peer(self, "ana", PORT, "--no-discovery", cwd=self.folder, PYTHONPATH=path)
        ana.expect(r"opendaq-chat: the Python package emoji is missing, run this and start the app again: "
                   + re.escape(f"{sys.executable} -m pip install -e {clone}"))
        self.assertEqual((ana.exit_code(), len(ana.lines)), (1, 1), ana.lines)
        (fake / "installed").touch()
        self.expect_still_running(self.start("ana", PORT, clone, "--no-discovery"))

    def test_failed_pull_keeps_the_app_running(self):
        def change(clone):
            (clone / "opendaq_chat" / "commands.py").write_text("# mine")

        def change_with_autostash(clone):
            git(clone, "config", "merge.autostash", "true")
            change(clone)

        def commit(clone):
            git(clone, "commit", "--allow-empty", "-m", "mine")

        local_changes = r"Your local changes to .* overwritten by merge: opendaq_chat/commands\.py"
        cases = {
            "changes": (change, local_changes),
            "autostash": (change_with_autostash, local_changes),
            "diverged": (commit, "your clone and its origin have diverged"),
            "offline": (lambda clone: git(clone, "remote", "set-url", "origin", "ssh://127.0.0.1:1/x"),
                        "ssh: connect to host 127.0.0.1 port 1: .*"),
            "no-upstream": (lambda clone: git(clone, "branch", "--unset-upstream"),
                            r"There is no tracking information for the current branch\."),
        }
        clones = {name: self.clone(name) for name in cases}
        self.publish()
        for name, (prepare, why) in cases.items():
            with self.subTest(name):
                ana = self.start("ana", PORT, clones[name], "--no-discovery")
                prepare(clones[name])
                ana.send("/update")
                ana.expect(rf"\* could not update: {why}")
                self.expect_still_running(ana)

    def test_folder_that_is_not_the_clone(self):
        # Like an app that is installed inside someone else's repository.
        folder = self.source / "copy"
        folder.mkdir()
        self.copy_app(folder)
        ana = self.start("ana", PORT, folder, "--no-discovery")
        ana.send("/update")
        ana.expect(r"\* can't update: .* is not a git clone, or git can't read it")
        self.expect_still_running(ana)


if __name__ == "__main__":
    unittest.main()
