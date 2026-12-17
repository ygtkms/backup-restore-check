import unittest

from backup_restore_check.units import parse_duration, parse_size


class UnitsTest(unittest.TestCase):
    def test_sizes(self):
        self.assertEqual(parse_size("10MB"), 10_000_000)
        self.assertEqual(parse_size("2GiB"), 2 * 2**30)
        self.assertEqual(parse_size(512), 512)
        self.assertEqual(parse_size("1.5 kb"), 1500)
        for bad in ("ten", "5XB", -1):
            with self.assertRaises(ValueError):
                parse_size(bad)

    def test_durations(self):
        self.assertEqual(parse_duration("26h"), 26 * 3600)
        self.assertEqual(parse_duration("1h30m"), 5400)
        self.assertEqual(parse_duration(90), 90)
        for bad in ("soon", "5y", "h"):
            with self.assertRaises(ValueError):
                parse_duration(bad)
