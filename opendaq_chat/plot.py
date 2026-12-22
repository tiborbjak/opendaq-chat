"""Draws the signal that someone shares on one line."""
import logging
import math
import threading
from collections import deque

import opendaq as daq
from prompt_toolkit.utils import get_cwidth

from .messages import clean, clean_name

log = logging.getLogger("opendaq_chat")

INTERVAL = 0.1
MAX_VALUES = 60
MAX_UNIT_LENGTH = 8
STOP_TIMEOUT = 5
BLOCKS = "▁▂▃▄▅▆▇█"
NUMBERS = {getattr(daq.SampleType, name) for name in (
    "Float32", "Float64", "Int8", "Int16", "Int32", "Int64", "UInt8", "UInt16", "UInt32", "UInt64")}


def sparkline(values):
    """Returns one block per value, scaled to their range, and a space for a value that isn't finite."""
    finite = [value / 2 for value in values if math.isfinite(value)]  # halved, so the range can't overflow
    low = min(finite, default=0)
    span = max(finite, default=0) - low

    def block(value):
        if not math.isfinite(value):
            return " "
        return BLOCKS[int((value / 2 - low) / span * (len(BLOCKS) - 1) + 0.5)] if span else BLOCKS[3]

    return "".join(map(block, values))


def cut(text, width):
    """Returns the start of the text that fits into this many terminal columns."""
    while get_cwidth(text) > width:
        text = text[:-1]
    return text


def plot_line(label, unit, values, width):
    """Returns the label, the latest values that fit and the last one as a number, in at most `width` columns."""
    label = cut(label, width // 2)
    if not values:
        return cut(f"{label}  waiting for data", width)
    last = values[-1]
    number = f"{last:.2f}" if last == 0 or not math.isfinite(last) or 0.01 <= abs(last) < 1e6 else f"{last:.2e}"
    end = f"{number:>7} {unit}".rstrip()
    columns = min(width - get_cwidth(label) - get_cwidth(end) - 4, MAX_VALUES)
    if columns < 1:
        return cut(end.strip(), width)
    return f"{label}  {sparkline(values[-columns:]):>{columns}}  {end}"


def shared_signal(device):
    """Returns the first signal of the devices inside this one, or None."""
    return next((signal for shared in device.devices for channel in shared.channels_recursive
                 for signal in channel.signals), None)


def check(descriptor):
    """Raises ValueError unless the samples are plain numbers."""
    if (descriptor.sample_type not in NUMBERS or descriptor.rule.type != daq.DataRuleType.Explicit
            or descriptor.dimensions or descriptor.struct_fields or descriptor.post_scaling):
        raise ValueError("the samples aren't plain numbers")


def last_sample(packets):
    """Returns the last sample and its unit, or None if there is none. Raises ValueError if it isn't a plain number."""
    for packet in reversed(packets):
        if daq.IDataPacket.can_cast_from(packet):
            packet = daq.IDataPacket.cast_from(packet)
            if packet.sample_count:
                check(packet.data_descriptor)
                unit = packet.data_descriptor.unit
                return float(packet.last_value), clean(unit.symbol)[:MAX_UNIT_LENGTH] if unit else ""


class Plot:
    """Keeps the screen's plot up to date from a thread, one value per interval."""

    def __init__(self, screen):
        self._screen = screen
        self._thread = None

    def start(self, name, source):
        """Plots what `source.shared_signal()` returns, until that changes."""
        self.stop()
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(name, source, self._stopped), daemon=True)
        self._thread.start()

    def stop(self):
        """Returns whether there was a plot."""
        if not self._thread or not self._thread.is_alive():
            return False
        self._stopped.set()
        self._thread.join(STOP_TIMEOUT)
        return True

    def _run(self, name, source, stopped):
        end = f"the plot of {name}'s signal has ended"
        try:
            self._draw(name, source, stopped)
        except ValueError as error:
            end = f"can't plot {name}'s signal: {error}"
        except Exception:
            log.exception("the plot failed")
        self._screen.plot(None)
        if not stopped.is_set():
            self._screen.notice(end)

    def _draw(self, name, source, stopped):
        signal = source.shared_signal()
        if signal is None:
            return
        reader = daq.PacketReader(signal)
        label = f"{name}'s {clean_name(signal.name)}"
        unit = ""
        values = deque(maxlen=MAX_VALUES)
        while not stopped.wait(INTERVAL) and source.shared_signal() == signal:
            if sample := last_sample(reader.read_all()):
                value, unit = sample
                values.append(value)
            self._screen.plot(plot_line(label, unit, list(values), self._screen.columns()))
