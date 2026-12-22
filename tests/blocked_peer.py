"""The app behind something that drops incoming connections, until it gets SIGUSR1.

With --no-discovery it still announces itself, but doesn't look for others.
"""
import signal
import socket

from opendaq_chat import cli
from opendaq_chat.core import chat


class BlockedServer(chat.Server):
    def __init__(self, name, serial, room, ports, discovery, *args):
        super().__init__(name, serial, room, ports, True, *args)
        self.stop()
        # Still announced, as only the port is blocked.
        self._server.enable_discovery()
        # Once this many wait to be accepted, the system drops all others.
        self._listener = socket.create_server(("", self.port), backlog=0)
        self._waiting = [socket.socket() for _ in range(3)]
        for each in self._waiting:
            each.setblocking(False)
            each.connect_ex(("127.0.0.1", self.port))
        if hasattr(signal, "SIGUSR1"):
            signal.signal(signal.SIGUSR1, lambda *args: self._unblock())

    def _unblock(self):
        for each in (*self._waiting, self._listener):
            each.close()
        self._instance.remove_server(self._server)
        self.port, self._server = self._serve([self.port])
        self._server.enable_discovery()


chat.Server = BlockedServer
cli.run()
