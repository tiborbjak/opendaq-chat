import signal
import sys

from .install import ADVICE


def main():
    try:
        try:
            # Importing openDAQ takes long enough for a Ctrl+C.
            from .cli import run
        except ModuleNotFoundError as error:
            # pip can't get openDAQ.
            if error.name.partition(".")[0] in ("opendaq", "opendaq_chat"):
                raise
            sys.exit(f"opendaq-chat: the Python package {error.name} is missing, {ADVICE}")

        return run()
    except KeyboardInterrupt:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        return 0


if __name__ == "__main__":
    sys.exit(main())
