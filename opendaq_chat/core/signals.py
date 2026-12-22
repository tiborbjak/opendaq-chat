"""Reads the signal that someone shares."""
import logging

import opendaq as daq

from ..text import clean, clean_name

log = logging.getLogger("opendaq_chat")

MAX_UNIT_LENGTH = 8
NUMBERS = {getattr(daq.SampleType, name) for name in (
    "Float32", "Float64", "Int8", "Int16", "Int32", "Int64", "UInt8", "UInt16", "UInt32", "UInt64")}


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


def shared_name(source):
    """Returns the name of the signal that a peer or my server shares, or "" if there is none."""
    try:
        signal = source.shared_signal()
        return clean_name(signal.name) if signal else ""
    except Exception:
        # The shared device can go away while it is looked at.
        log.warning("could not see what %r shares", source.name, exc_info=True)
        return ""


class Watch:
    """Reads what a peer or my server shares now, until that changes."""

    def __init__(self, source):
        self._source = source
        self.serial = source.serial
        self.owner = source.name
        self._signal = source.shared_signal()
        self.name = clean_name(self._signal.name) if self._signal else ""
        self._reader = daq.PacketReader(self._signal) if self._signal else None
        # Why there is nothing more to read.
        self.ended = ""

    def read(self):
        """Returns the last value and its unit, or {} if there is no new one."""
        try:
            signal = self._source.shared_signal()
            if signal == self._signal:
                sample = last_sample(self._reader.read_all())
                return {"value": sample[0], "unit": sample[1]} if sample else {}
            self.ended = "changed" if signal else "stopped_sharing"
        except ValueError:
            self.ended = "not_plain_numbers"
        except Exception:
            log.exception("could not read the signal of %r", self.owner)
            self.ended = "stopped_sharing"
        if self._source.left:
            self.ended = "left"
        return {}
