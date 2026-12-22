import signal
import sys


def main():
    try:
        # Importing openDAQ takes long enough for a Ctrl+C.
        from .cli import run

        return run()
    except KeyboardInterrupt:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        return 0


if __name__ == "__main__":
    sys.exit(main())
