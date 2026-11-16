"""2h (stand 3.3.7.23, 3.3.7.25): ``kaskadctl gw groups`` said «последний шаг с 23:35» for a group on its last step
since the day before, while the panel says «все выходы недоступны с 14.11, 11:39». Now the CLI time carries the date
when it is not today on the server's clock (as the panel's fmtTs): ru «14.11, 11:39», en «Nov 14, 11:39»; another year —
with it. The seed of ``last_since`` itself — tests/gw/test_last_since_restart.py."""

import calendar
import time
import unittest
from unittest import mock

from kaskad.gw import cli_policy, live
from tests.serverlang import server


def at(y, mo, d, h, mi):                          # a moment given on the server's clock (UTC+03:00 here)
    return calendar.timegm((y, mo, d, h, mi, 0)) - 3 * 3600


MSK = mock.patch.object(live, "_local", lambda ts: time.gmtime(ts + 3 * 3600) if isinstance(ts, (int, float)) and not isinstance(ts, bool) else None)


class ClockDayTest(unittest.TestCase):
    def test_today_time_only_another_day_with_the_date(self):
        now = at(2026, 11, 15, 0, 14)
        with MSK, server("ru"):
            self.assertEqual(live._clock_day(at(2026, 11, 15, 0, 1), now), "00:01")
            self.assertEqual(live._clock_day(at(2026, 11, 14, 11, 39), now), "14.11, 11:39")
            self.assertEqual(live._clock_day(at(2025, 12, 31, 23, 59), now), "31.12.2025, 23:59")
            self.assertEqual(live._clock_day(None, now), "")
        with MSK, server("en"):
            self.assertEqual(live._clock_day(at(2026, 11, 14, 11, 39), now), "Nov 14, 11:39")
            self.assertEqual(live._clock_day(at(2026, 11, 15, 0, 1), now), "00:01")

    def test_groups_line_of_the_cli(self):
        now = at(2026, 11, 15, 0, 14)
        g = {"exits": ["e-0123456789"], "last_step": "block", "no_exit_since": at(2026, 11, 14, 11, 39)}
        with MSK, server("ru"), mock.patch.object(cli_policy, "_now", lambda: now):
            self.assertEqual(cli_policy._now_word(g), "последний шаг с 14.11, 11:39")
            self.assertEqual(cli_policy._now_word(dict(g, no_exit_since=at(2026, 11, 14, 23, 35) + 3600)), "последний шаг с 00:35")
        with MSK, server("en"), mock.patch.object(cli_policy, "_now", lambda: now):
            self.assertIn("Nov 14, 11:39", cli_policy._now_word(g))


if __name__ == "__main__":
    unittest.main()
