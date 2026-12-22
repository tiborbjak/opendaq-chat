"""Updates the git clone that the app runs from, and restarts the app."""
import logging
import os
import re
import signal
import subprocess
import sys
from pathlib import Path

from .messages import clean

log = logging.getLogger("opendaq_chat")

CLONE = Path(__file__).resolve().parents[1]
GIT_TIMEOUT = 60
PIP_TIMEOUT = 600
IMPORT_TIMEOUT = 60
STOP_TIMEOUT = 5


class UpdateFailed(Exception):
    """The message tells the user why."""


def run_quietly(*command, timeout, **env):
    """Returns the exit code and the output, without ever asking anything on the terminal."""
    # In its own session, it has no terminal and can be stopped along with the processes it starts.
    with subprocess.Popen(command, cwd=CLONE, env={**os.environ, **env}, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
                          start_new_session=True) as process:
        try:
            output, _ = process.communicate(timeout=timeout)
        except BaseException:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
            else:
                os.killpg(process.pid, signal.SIGTERM)
            process.wait(STOP_TIMEOUT)
            raise
    if process.returncode:
        log.warning("%s returned %d:\n%s", command, process.returncode, output)
    return process.returncode, output


def git(*args):
    ssh = os.environ.get("GIT_SSH_COMMAND")
    if not ssh and args[0] == "pull":
        ssh = git("config", "core.sshCommand")[1].strip()
    return run_quietly("git", *args, timeout=GIT_TIMEOUT, LC_ALL="C", GIT_TERMINAL_PROMPT="0",
                       GIT_SSH_COMMAND=f"{ssh or 'ssh'} -o BatchMode=yes")


def current_version():
    """Returns the commit of the clone and its number of commits. Each is None if unknown."""
    try:
        code, output = git("rev-parse", "--show-prefix", "--is-shallow-repository", "HEAD")
        # With a prefix, the app is only somewhere inside another repository.
        if code or not output.startswith("\n"):
            return None, None
        shallow, commit = output.split()
        return commit, None if shallow == "true" else int(git("rev-list", "--count", commit)[1])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        log.exception("could not find out the version")
        return None, None


def update(running):
    """Updates the clone. Returns whether it now differs from the running commit. Raises UpdateFailed."""
    if not running:
        raise UpdateFailed(f"can't update: {CLONE} is not a git clone, or git can't read it")
    try:
        code, output = git("pull", "--ff-only", "--no-autostash")
    except subprocess.TimeoutExpired:
        raise UpdateFailed(f"could not update: no answer within {GIT_TIMEOUT} seconds") from None
    if code:
        raise UpdateFailed(f"could not update: {reason(output)}")
    if current_version()[0] == running:
        return False
    if git("diff", "--quiet", running, "HEAD", "--", "pyproject.toml")[0]:
        install()
    check_import()
    return True


def reason(output):
    """Returns the line of git's output that says what went wrong."""
    if "Not possible to fast-forward" in output:
        return "your clone and its origin have diverged"
    lines = [line for line in output.splitlines() if not re.match(r"From |hint:|\W*warning|\s|$", line, re.IGNORECASE)]
    files = re.findall(r"^\t(.+)", output, re.MULTILINE)
    line = re.sub(r"^(fatal|error): ", "", lines[0]) if lines else "git failed, see the log"
    return clean(f"{line} {', '.join(files)}").strip()[:300]


def install():
    command = [sys.executable, "-m", "pip", "install", "-e", str(CLONE)]
    try:
        failed = run_quietly(*command, timeout=PIP_TIMEOUT)[0]
    except subprocess.TimeoutExpired:
        failed = True
    if failed:
        raise UpdateFailed("updated, but could not install it. Quit, run this and start the app again: "
                           + subprocess.list2cmdline(command))


def check_import():
    try:
        failed = run_quietly(sys.executable, "-c", "import opendaq_chat.cli", timeout=IMPORT_TIMEOUT)[0]
    except subprocess.TimeoutExpired:
        failed = True
    if failed:
        raise UpdateFailed("updated, but the new version doesn't start, see the log. This one keeps running")


def restart(arguments):
    """Runs the app again in this terminal. The old one must no longer serve."""
    command = [sys.executable, "-m", "opendaq_chat", *arguments]
    # Python looks for modules in the current folder first.
    os.chdir(CLONE)
    if sys.platform == "win32":
        return subprocess.call(command)
    # openDAQ's sockets would stay open in the new process otherwise.
    for fd in map(int, os.listdir("/dev/fd")):
        try:
            os.set_inheritable(fd, fd <= 2)
        except OSError:  # the one that listed them
            pass
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    os.execv(sys.executable, command)
