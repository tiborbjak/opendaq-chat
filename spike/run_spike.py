"""Checks that two receivers get every message of one sender, intact and in order, and that all three exit cleanly."""
import json
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).parent
PORT = 7510
CASES = {
    "plain and non-ASCII": ["hello", "žluťoučký kůň", "🎉👩‍👩‍👧 日本語", "two\nlines"],
    "empty": [""],
    "50 KB": ["ž🎉x" * 7200],
    "burst of 200": [f"message {i}" for i in range(200)],
}


class Peer:
    def __init__(self, name, script):
        self.name = name
        self.stderr = tempfile.TemporaryFile()
        self.process = subprocess.Popen([sys.executable, HERE / script, str(PORT)], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=self.stderr, text=True, encoding="utf-8")
        self.lines = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put("")

    def line(self, timeout):
        """Returns the next line, "" once the process has closed its output, or None on timeout."""
        try:
            line = self.lines.get(timeout=max(0, timeout))
        except queue.Empty:
            return None
        if not line:
            self.lines.put("")
        return line

    def wait_ready(self):
        line = self.line(15)
        if line != "ready\n":
            print(f"FAIL {self.name} did not start, printed {line!r}")
        return line == "ready\n"

    def close_stdin(self):
        try:
            self.process.stdin.close()
        except BrokenPipeError:
            pass

    def exited_cleanly(self):
        try:
            code = self.process.wait(10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
            code = "none, killed after 10 s"
        if code != 0:
            self.stderr.seek(0)
            print(f"FAIL {self.name} exit code: {code}\n{self.stderr.read().decode(errors='replace')}")
        return code == 0


def text_of(line):
    """Returns the text of a packet that holds exactly one message in UInt8 samples, otherwise the packet itself."""
    record = json.loads(line)
    try:
        return json.loads(record["data"])["text"] if record["sample_type"] == "UInt8" else record
    except ValueError:
        return record


def check_messages(sender, receivers):
    ok = True
    for name, texts in CASES.items():
        sender.process.stdin.write("".join(json.dumps(text) + "\n" for text in texts))
        sender.process.stdin.flush()
        for receiver in receivers:
            deadline = time.monotonic() + 5
            got = []
            while len(got) < len(texts) and (line := receiver.line(deadline - time.monotonic())):
                got.append(text_of(line))
            passed = got == texts
            ok &= passed
            print(f"{'ok  ' if passed else 'FAIL'} {name}, {receiver.name}: {len(got)}/{len(texts)} packets")
            if not passed:
                wrong = next((g for g, t in zip(got, texts) if g != t), "none, some are missing")
                print(f"     first wrong packet: {str(wrong)[:200]}")
    for receiver in receivers:
        if extra := receiver.line(1):
            ok = False
            print(f"FAIL {receiver.name} got an extra packet: {extra[:200]}")
    return ok


def main():
    peers = [Peer("sender", "sender.py")]
    try:
        ok = peers[0].wait_ready()
        if ok:
            peers += [Peer(f"receiver {number}", "receiver.py") for number in (1, 2)]
            ok = all([peer.wait_ready() for peer in peers[1:]]) and check_messages(peers[0], peers[1:])
    finally:
        for peer in peers:
            peer.close_stdin()
        clean = all([peer.exited_cleanly() for peer in peers])
    return 0 if ok and clean else 1


if __name__ == "__main__":
    sys.exit(main())
