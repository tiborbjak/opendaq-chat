import math
import unittest
from types import SimpleNamespace

import opendaq as daq
from prompt_toolkit.utils import get_cwidth

from opendaq_chat.commands import COMMANDS
from opendaq_chat.core.signals import last_sample
from opendaq_chat.plot import plot_line, sparkline

NAN, INF = math.nan, math.inf


class DrawingTest(unittest.TestCase):
    def test_values_are_scaled_to_their_range(self):
        for values in (range(8), range(-700, 100, 100), [i * 1e-9 for i in range(8)]):
            self.assertEqual(sparkline(values), "▁▂▃▄▅▆▇█")
        self.assertEqual(sparkline([-1.7e308, 0, 1.7e308]), "▁▅█")

    def test_flat_and_missing_values(self):
        self.assertEqual(sparkline([5, 5, 5]), "▄▄▄")
        self.assertEqual(sparkline([0, NAN, INF, -INF, 1]), "▁   █")
        self.assertEqual(sparkline([NAN, INF]), "  ")
        self.assertEqual(sparkline([]), "")

    def test_line_shows_the_latest_values_and_the_last_one(self):
        self.assertEqual(plot_line("ana's AI0", "V", [9, 0, 7], 24), "ana's AI0  ▁█     7.00 V")
        self.assertEqual(plot_line("ana's AI0", "V", [7], 24), "ana's AI0   ▄     7.00 V")

    def test_line_never_exceeds_the_width(self):
        for label in ("ana's AI0", "名" * 32, "x" * 70):
            for values in ([], [NAN], [-INF], [-1.234e300, 1], [1, -1.234e300], list(range(100))):
                for width in range(1, 120):
                    line = plot_line(label, "V", values, width)
                    self.assertLessEqual(get_cwidth(line), width, line)


def packet(sample_type=daq.SampleType.Float64, count=3, value=0, **attributes):
    builder = daq.DataDescriptorBuilder()
    builder.sample_type = sample_type
    for name, attribute in attributes.items():
        setattr(builder, name, attribute)
    result = daq.DataPacket(builder.build(), count, 0)
    if value:
        memoryview(result.raw_data).cast("B").cast("d")[count - 1] = value
    return result


class SampleTest(unittest.TestCase):
    def test_last_sample(self):
        unit = daq.Unit(-1, "\x1b[2J" + "V" * 100, "", "")
        self.assertEqual(last_sample([packet(value=1), packet(value=2.5, unit=unit), packet(count=0)]),
                         (2.5, "\ufffd[2JVVVV"))
        self.assertIsNone(last_sample([]))

    def test_refuses_samples_that_are_not_plain_numbers(self):
        linear = daq.LinearDataRule(1, 0)
        for bad in (packet(daq.SampleType.ComplexFloat64), packet(daq.SampleType.RangeInt64),
                    packet(rule=linear, count=10**9),
                    packet(dimensions=[daq.Dimension(daq.LinearDimensionRule(1, 0, 5), None, "")])):
            with self.assertRaises(ValueError):
                last_sample([bad])


class CommandTest(unittest.TestCase):
    def test_who_can_not_be_plotted(self):
        notices = []
        silent = SimpleNamespace(shared_signal=lambda: None)
        peers = {"bob": [silent], "cyn": [silent, silent]}
        app = SimpleNamespace(name="ana", server=silent, room=SimpleNamespace(named=lambda name: peers.get(name, [])),
                              screen=SimpleNamespace(notice=notices.append, can_plot=True),
                              plot=SimpleNamespace(stop=lambda: False))
        for name in ("", "dee", "bob", "ana", "cyn", "off"):
            COMMANDS["/plot"].handler(app, name)
        for notice, expected in zip(notices, ("the name of", "nobody here is called dee", "bob isn't sharing",
                                              "ana isn't sharing", "2 people here are called cyn", "no plot"), strict=True):
            self.assertIn(expected, notice)
