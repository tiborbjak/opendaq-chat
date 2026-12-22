"""Reads the signal that someone shares."""
import opendaq as daq

from ..text import clean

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
