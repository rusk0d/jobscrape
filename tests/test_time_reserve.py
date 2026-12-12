import unittest

from scrap import time_reserve


class TimeReserve(unittest.TestCase):
    def test_long_timeout_keeps_two_minutes(self):
        self.assertEqual(time_reserve(15 * 60_000), 120_000)

    def test_short_timeout_keeps_a_quarter(self):
        # a 1-minute Lambda must still have 45 s for jobs
        self.assertEqual(time_reserve(60_000), 15_000)

    def test_never_negative(self):
        self.assertEqual(time_reserve(0), 0)


if __name__ == "__main__":
    unittest.main()
