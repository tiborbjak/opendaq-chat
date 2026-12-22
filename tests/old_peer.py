"""The app without the `History` function, as in older versions."""
from opendaq_chat import cli


class OldServer(cli.Server):
    def _serve(self, ports):
        self._instance.root_device.remove_property("History")
        return super()._serve(ports)


cli.Server = OldServer
cli.run()
