import unittest

from archive_disk import summarize
from l1_linux import cpu_rate, rate


class Semantics(unittest.TestCase):
    def test_rates(self):
        self.assertEqual(rate(None, 0, 2), (None, "warmup"))
        self.assertEqual(rate(4, 4, 2), (0, "valid"))
        self.assertEqual(rate(4, 10, 2), (3, "valid"))
        self.assertEqual(rate(4, None, 2), (None, "missing"))
        self.assertEqual(rate(4, 2, 2), (None, "reset"))
        self.assertEqual(rate(4, 6, 0), (None, "missing"))

    def test_cpu_excludes_wait(self):
        start = (0,) * 8
        end = (2, 0, 1, 5, 2, 0, 0, 0)
        self.assertEqual(cpu_rate(None, end), (None, "warmup"))
        self.assertEqual(cpu_rate(start, end), (30, "valid"))
        self.assertEqual(cpu_rate(end, start), (None, "reset"))
        self.assertEqual(cpu_rate(start, start), (None, "missing"))

    def test_archive_gaps(self):
        rows = [dict(source="linux-proc-statvfs-v1", index=i, expected=3, interval_s=1,
                     sampled_at=f"2026-01-01T00:00:0{i}+00:00", root=None,
                     quality={"root": "denied"}) for i in (0, 2)]
        _, info = summarize(rows, "lab", "vm")
        self.assertEqual(info["missing_slots"], [1])
        self.assertEqual(info["unavailable"], 2)
        self.assertEqual(info["long_intervals"], [[0, 2]])
        with self.assertRaises(ValueError):
            summarize(rows[::-1], "lab", "vm")
