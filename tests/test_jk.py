import pathlib
import struct
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "src"))
from alerts import Alerts
from jkbms import Assembler, parse_cell_info, plausible, request


def frame(soc=90, current=-5000):
    f = bytearray(300)
    f[:5] = b"\x55\xaa\xeb\x90\x02"
    for i in range(8):
        struct.pack_into("<H", f, 6 + 2 * i, 3300 + i)
    struct.pack_into("<I", f, 70, 0xFF)
    struct.pack_into("<I", f, 150, 26428)
    struct.pack_into("<i", f, 158, current)
    f[173] = soc
    f[299] = sum(f[:299]) & 0xFF
    return bytes(f)


class Tests(unittest.TestCase):
    def test_only_read_requests(self):
        self.assertEqual(request(0x96).hex(), "aa5590eb96" + "00" * 14 + "10")
        with self.assertRaises(ValueError):
            request(0x1D)

    def test_chunks_junk_and_lost_chunk(self):
        good = frame()
        bad = good[:100] + good[120:]
        a, out = Assembler(), []
        stream = b"AT\r\n" + good + bad + good + good
        for i in range(0, len(stream), 20):
            out += a.feed(stream[i:i + 20])
        self.assertEqual(out, [good] * 3)

    def test_discharge_is_negative(self):
        d = parse_cell_info(frame(), True)
        self.assertEqual((d["soc"], d["current"], len(d["cells"])), (90, -5.0, 8))
        self.assertAlmostEqual(d["delta"], 0.007)

    def test_unknown_layout_is_rejected(self):
        d = parse_cell_info(frame(), True)
        self.assertTrue(plausible(d))
        self.assertFalse(plausible({**d, "voltage": 52.0}))
        self.assertFalse(plausible({**d, "cells": []}))
        self.assertFalse(plausible({**d, "soc": 200}))

    def test_custom_limits(self):
        d = parse_cell_info(frame(35), True)
        self.assertEqual(len(Alerts({"low_percent": 40}).check(d)), 1)

    def test_alert_once_then_rearm(self):
        a = Alerts()
        run = lambda soc: [t for t, _ in a.check(parse_cell_info(frame(soc), True))]
        self.assertEqual([run(s) for s in (50, 20, 19, 22, 20, 10, 9, 30, 20, )],
                         [[], ["Battery low"], [], [], [], ["Battery critical"], [], [],
                          ["Battery low"]])
        self.assertEqual([t for t, _ in Alerts().check(parse_cell_info(frame(5), True))],
                         ["Battery critical"])


if __name__ == "__main__":
    unittest.main()
