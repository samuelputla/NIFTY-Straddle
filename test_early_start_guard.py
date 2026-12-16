import unittest
from datetime import datetime, time
from early_start_guard import too_early, IST


class EarlyStartGuardTests(unittest.TestCase):
    def test_misfired_morning_runs_are_too_early(self):
        self.assertTrue(too_early(datetime(2026, 12, 16, 4, 58, tzinfo=IST), time(8, 45)))
        self.assertTrue(too_early(datetime(2026, 12, 16, 5, 13, tzinfo=IST), time(8, 45)))

    def test_on_time_and_late_runs_continue(self):
        self.assertFalse(too_early(datetime(2026, 12, 16, 8, 45, tzinfo=IST), time(8, 45)))
        self.assertFalse(too_early(datetime(2026, 12, 16, 9, 10, tzinfo=IST), time(8, 45)))

    def test_close_verify_guard(self):
        self.assertTrue(too_early(datetime(2026, 12, 16, 9, 59, tzinfo=IST), time(15, 0)))
        self.assertFalse(too_early(datetime(2026, 12, 16, 15, 5, tzinfo=IST), time(15, 0)))


if __name__ == '__main__':
    unittest.main()
