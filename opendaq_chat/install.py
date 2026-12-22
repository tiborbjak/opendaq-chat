"""How to install the packages that the app needs. Doesn't need any of them itself."""
import subprocess
import sys
from pathlib import Path

CLONE = Path(__file__).resolve().parents[1]
COMMAND = [sys.executable, "-m", "pip", "install", "-e", str(CLONE)]
ADVICE = "run this and start the app again: " + subprocess.list2cmdline(COMMAND)
