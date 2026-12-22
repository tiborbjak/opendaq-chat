"""The app without the functions `History` and `Deliver`, as in older versions."""
from opendaq_chat import cli


class OldServer(cli.Server):
    def _serve(self, ports):
        for name in ("History", "Deliver"):
            self._instance.root_device.remove_property(name)
        return super()._serve(ports)


cli.Server = OldServer
cli.run()
