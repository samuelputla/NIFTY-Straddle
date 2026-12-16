"""Stop a scheduled paper collector that GitHub started far too early.

GitHub schedule delivery is best effort and has fired runs hours before their
cron time (16 Dec 2026: 04:58 and 05:13 IST instead of 08:55 and 09:10). Such a
run holds the previous day's FYERS token and blocks the 09:10 fallback, so it
must end at once and leave the restart to the fallback workflow.
"""
import sys
from datetime import datetime, time
from zoneinfo import ZoneInfo

IST = ZoneInfo('Asia/Kolkata')


def too_early(now, earliest):
    return now.astimezone(IST).time() < earliest


def main(argv):
    hour, minute = (int(part) for part in (argv[1] if len(argv) > 1 else '08:45').split(':'))
    earliest = time(hour, minute)
    now = datetime.now(IST)
    if too_early(now, earliest):
        raise SystemExit(f"STARTED TOO EARLY: GitHub started this scheduled run at {now:%H:%M} IST, "
                         f"before {earliest:%H:%M} IST. Ending it so the 09:10 fallback can start a fresh run with today's token.")
    print(f'Start time {now:%H:%M} IST is at or after {earliest:%H:%M} IST')


if __name__ == '__main__':
    main(sys.argv)
