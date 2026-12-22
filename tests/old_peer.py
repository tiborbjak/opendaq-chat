"""The app without the functions `History` and `Deliver`, as in older versions."""
from opendaq_chat import cli
from opendaq_chat.core import chat


class OldServer(chat.Server):
    def _serve(self, ports):
        for name in ("History", "Deliver"):
            self._instance.root_device.remove_property(name)
        return super()._serve(ports)


chat.Server = OldServer
cli.run()
