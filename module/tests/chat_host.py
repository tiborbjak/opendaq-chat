"""A plain openDAQ host with chats in it. Each line of stdin is a JSON list of a command and its arguments, and each line
of stdout an event with the key of its chat, or a result."""
import json
import sys
import threading
import time

import opendaq as daq


class Frontend:
    """Uses one chat the way an app would."""

    def __init__(self, instance, key, config):
        block_type = daq.IFunctionBlockType.cast_from(instance.available_function_block_types["OpenDAQChat"])
        settings = block_type.create_default_config()
        for name, value in config.items():
            settings.set_property_value(name, value)
        self._key = key
        self.block = instance.add_function_block("OpenDAQChat", settings)
        self._shown = daq.EventHandler(self._on_core_event)
        self.block.on_component_core_event + self._shown
        self._arrived = threading.Event()
        self._closed = False
        self._reader = daq.PacketReader(self.block.signals[0])
        self._reader.on_data_available = daq.Procedure(self._arrived.set)
        self._arrived.set()
        self._thread = threading.Thread(target=self._follow)
        self._thread.start()

    def _follow(self):
        while self._arrived.wait() and not self._closed:
            self._arrived.clear()
            for packet in self._reader.read_all():
                if daq.IDataPacket.can_cast_from(packet):
                    write({"chat": self._key, **json.loads(daq.IDataPacket.cast_from(packet).last_value)})

    def _on_core_event(self, sender, args):
        """Calls the chat, as openDAQ's GUI or any other frontend may do at this moment."""
        parameters = daq.ICoreEventArgs.cast_from(args).parameters
        if args.event_name != "PropertyValueChanged" or parameters["Name"] != "Chat":
            return
        lines = list(self.block.get_property_value("Chat"))
        self.call("Who")
        history = json.loads(self.call("History", 15))
        if lines and lines[-1].endswith("please answer"):
            self.call("Send", "answered by the handler")
        write({"chat": self._key, "event": "shown", "lines": lines, "history": history, "at": time.monotonic()})

    def call(self, function, *arguments):
        return daq.IFunction.cast_from(self.block.get_property_value(function))(*arguments)

    def flood(self, threads, count):
        """Sends from several threads while a callback of another reader calls the chat. Returns how many were accepted."""
        reader = daq.PacketReader(self.block.signals[0])
        reader.on_data_available = daq.Procedure(lambda: self.call("Who"))
        accepted = []
        workers = [threading.Thread(target=lambda: accepted.extend(filter(None, (
            self.call("Send", f"flood {i}") for i in range(count))))) for _ in range(threads)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        return len(accepted)

    def close(self):
        self.block.on_component_core_event - self._shown
        self._closed = True
        self._arrived.set()
        self._thread.join()


def write(content):
    sys.stdout.write(json.dumps(content) + "\n")
    sys.stdout.flush()


def run(command, *arguments):
    if command == "serve":
        config = daq.IServerType.cast_from(instance.available_server_types["OpenDAQNativeStreaming"]).create_default_config()
        config.set_property_value("NativeStreamingPort", arguments[0])
        instance.add_server("OpenDAQNativeStreaming", config)
    elif command == "add":
        key, config = arguments
        chats[key] = Frontend(instance, key, config)
    elif command == "remove":
        chat = chats.pop(arguments[0])
        instance.remove_function_block(chat.block)
        chat.close()
    elif command == "get":
        value = chats[arguments[0]].block.get_property_value(arguments[1])
        return list(value) if arguments[1] == "Chat" else value
    elif command == "set":
        chats[arguments[0]].block.set_property_value(arguments[1], arguments[2])
    elif command == "call":
        return chats[arguments[0]].call(*arguments[1:])
    elif command == "flood":
        return chats[arguments[0]].flood(*arguments[1:])
    elif command == "devices":
        return len(instance.devices)


builder = daq.InstanceBuilder()
builder.add_module_path(sys.argv[1])
builder.add_logger_sink(daq.StdErrLoggerSink())
builder.global_log_level = daq.LogLevel.Off
instance = builder.build()
chats = {}
write({"result": "ready"})
for line in sys.stdin:
    try:
        write({"result": run(*json.loads(line))})
    except Exception as error:
        write({"error": f"{type(error).__name__}: {error}"})
for key in list(chats):
    run("remove", key)
del instance
write({"result": "done"})
