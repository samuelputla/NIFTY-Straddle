"""Allowlisted paper-only fallback dispatcher for an independent cloud wake-up."""
import argparse
import json
import os
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from automation_dispatch import GitHub, ACTIVE
from market_calendar import session_allowed

IST = ZoneInfo('Asia/Kolkata')
BOOK = '1yWpG7oLIpdT7MeX9yRQb6c1jTKXcfCDt4mH_x6mpeWI'
TARGETS = {
    # A final 09:25 readiness gate can dispatch only until 09:35 IST.
    # The Fixed Entry workflow independently rejects a run that reaches its
    # collector window late; this does not create a post-entry retry path.
    'fixed': ('straddle.yml', time(8,55), time(9,35), {'test_mode':'false','setup_only':'false'}, ['Straddle Fixed Summary']),
    'strangle': ('short-strangle.yml', time(9,10), time(9,35), {'mode':'collect'}, ['Short Strangle Summary']),
    'close': ('short-strangle.yml', time(15,7), time(18,0), {'mode':'verify'}, []),
}

def same_day(run, now):
    return datetime.fromisoformat(run['created_at'].replace('Z','+00:00')).astimezone(IST).date() == now.date()

def ended_before_window(key, run, now):
    """A run that finished before this target's window opened never reached entry.

    GitHub has fired schedules hours early; such runs end (cancelled, failed or
    stopped by early_start_guard.py) long before the window and must not stop
    the fallback from starting a real run. Failures inside the window still block.
    """
    if run.get('status') in ACTIVE or not run.get('updated_at'): return False
    ended = datetime.fromisoformat(run['updated_at'].replace('Z','+00:00')).astimezone(IST)
    return ended.date() == now.date() and ended.time() < TARGETS[key][1]

def relevant(key, run, now):
    if run.get('head_branch','main') != 'main': return False
    if ended_before_window(key, run, now): return False
    event = run.get('event')
    if event not in ('schedule','workflow_dispatch'): return False
    title = run.get('display_title','').lower()
    if 'setup' in title or 'connection check' in title or 'test mode' in title: return False
    if key in ('strangle','close'):
        created = datetime.fromisoformat(run['created_at'].replace('Z','+00:00')).astimezone(IST)
        if key == 'strangle' and 'verify' in title: return False
        if key == 'close':
            if 'collect' in title: return False
            if 'verify' not in title and created.time() < time(15,0): return False
        return run.get('status') in ACTIVE or created >= now - timedelta(minutes=14)
    return run.get('status') in ACTIVE or same_day(run,now)

def stopped_before_collectors(api, run):
    """A finished Fixed Entry run whose collector jobs never started took no entry.

    On 21 Dec 2026 the 09:11 run failed its FYERS token check in wait-for-session
    (token renewed a few minutes later), and the 09:25 fallback refused to retry.
    Only the collector (matrix) jobs can enter, so if every one of them was
    skipped the session is still untouched and a retry inside the window is safe.
    """
    if run.get('status') in ACTIVE or run.get('conclusion') not in ('failure', 'cancelled'): return False
    collectors = [j for j in api.jobs(run['id']) if j.get('name') != 'wait-for-session']
    return all(j.get('conclusion') == 'skipped' for j in collectors)

def check(api, key, now, has_entry, dry_run=False):
    workflow, start, end, inputs, tabs = TARGETS[key]
    if not start <= now.time() < end:
        return {'target':key,'status':'NOT DUE'}
    def blockers():
        found = [r for r in api.runs(workflow) if relevant(key,r,now)]
        if key == 'fixed': found = [r for r in found if not stopped_before_collectors(api, r)]
        return found
    found = blockers()
    if found:
        return {'target':key,'status':'EXISTS','runs':[r['html_url'] for r in found]}
    if tabs and has_entry(tabs,now.date().isoformat()):
        return {'target':key,'status':'SHEET PRESENT; NO RESTART'}
    if dry_run: return {'target':key,'status':'WOULD DISPATCH'}
    if blockers(): return {'target':key,'status':'RACING RUN; NO DISPATCH'}
    current = datetime.now(IST)
    if current.date() != now.date() or not start <= current.time() < end:
        return {'target':key,'status':'WINDOW ENDED'}
    api.dispatch(workflow,inputs)
    return {'target':key,'status':'DISPATCH ACCEPTED; START UNVERIFIED'}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--dry-run',action='store_true')
    args=parser.parse_args();now=datetime.now(IST)
    if os.getenv('GITHUB_EVENT_NAME')=='push':
        request=json.loads(Path('.automation/cloud-wakeup.json').read_text())
        issued=datetime.fromisoformat(request['issued_at'])
        if issued.tzinfo is None or request['date']!=now.date().isoformat() or not 0 <= (now-issued).total_seconds() <= 900:
            raise RuntimeError('Stale, future or wrong-session cloud wake-up')
    allowed,reason=session_allowed(now.date().isoformat())
    if not allowed:
        if 'outside verified' in reason: raise RuntimeError(reason)
        print(reason);return
    import gspread
    from google.oauth2.service_account import Credentials
    client=gspread.authorize(Credentials.from_service_account_info(json.loads(os.environ['GOOGLE_SERVICE_ACCOUNT_JSON']),scopes=['https://www.googleapis.com/auth/spreadsheets.readonly']))
    client.set_timeout((3,10));book=client.open_by_key(BOOK)
    def has_entry(tabs,day):
        return any(any(r and r[0]==day for r in book.worksheet(tab).get('A2:A2000')) for tab in tabs)
    api=GitHub(os.environ['GH_TOKEN'])
    results=[check(api,key,now,has_entry,args.dry_run) for key in TARGETS]
    report={'checked_at':now.isoformat(),'dry_run':args.dry_run,'results':results}
    Path('session-control-report.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as out:
            out.write('## Paper workflow fallback\n'+ '\n'.join('- '+r['target']+': '+r['status'] for r in results))

if __name__=='__main__':main()


