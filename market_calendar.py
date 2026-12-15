"""Normal NSE F&O sessions from the verified 2026 exchange calendar, plus a provisional January 2027 bridge."""
from datetime import date
SOURCE='https://nsearchives.nseindia.com/content/circulars/FAOP71777.pdf'
# This installation starts 30 October. Fail closed outside the covered periods.
CLOSURES={'2026-10-20','2026-11-10','2026-11-24','2026-12-25'}
VERIFIED=(date(2026,10,7),date(2026,12,31))
# PROVISIONAL: NSE had not published its 2027 holiday circular by 15 December 2026.
# 1-25 January 2027 contains no national or customary NSE holiday (Republic Day,
# 26 January, is the first expected one), so weekdays are treated as sessions.
# Replace this bridge with the full official 2027 list once NSE publishes it;
# an unannounced special closure in this window would not be detected.
PROVISIONAL=(date(2027,1,1),date(2027,1,25))
PROVISIONAL_CLOSURES=set()
def session_allowed(day):
 day=date.fromisoformat(str(day))
 provisional=PROVISIONAL[0]<=day<=PROVISIONAL[1]
 if not (VERIFIED[0]<=day<=VERIFIED[1] or provisional):
  return False,'Calendar outside verified 7 October 2026–25 January 2027 period (January 2027 provisional); update required'
 if day.weekday()>=5:return False,'Weekend; special sessions are not enabled'
 if day.isoformat() in CLOSURES|PROVISIONAL_CLOSURES:return False,'NSE F&O trading holiday'
 return True,'Provisional weekday session (2027 NSE circular pending)' if provisional else 'Normal weekday session'
