"""Read-only price replay for parallel exits; never changes 15:00 strategy rows."""
import argparse
import json
import math
import os
import time
from datetime import date, datetime, timedelta, timezone
from itertools import product
from pathlib import Path

from paper_option_charges import total_charges

IST = timezone(timedelta(hours=5, minutes=30))
BOOK = '1yWpG7oLIpdT7MeX9yRQb6c1jTKXcfCDt4mH_x6mpeWI'
START = date(2026, 12, 7)
TITLE = 'Exit Time Comparison'
MULTI_TITLE = 'Multi Strike Exit Comparison'
HEADERS = ['Event ID', 'Date', 'Strategy', 'Distance %', 'Expiry Choice', 'Expiry', 'SL %',
           'Parallel Deadline IST', 'CE Symbol', 'PE Symbol', 'Quantity', 'CE Entry', 'PE Entry',
           '15:00 CE Exit', '15:00 PE Exit', '15:00 Net P&L', 'Parallel CE Exit', 'Parallel PE Exit',
           'Parallel CE Exit Time IST', 'Parallel PE Exit Time IST', 'Parallel CE Reason', 'Parallel PE Reason',
           'Parallel Charges INR', 'Parallel Net P&L', 'Change Net P&L',
           'CE Window High', 'CE Window Low', 'PE Window High', 'PE Window Low',
           'CE Window Minutes', 'PE Window Minutes', 'Status', 'Evidence']
MULTI_HEADERS = ['Event ID', 'Date', 'Straddle Expiry Choice', 'Straddle SL %', 'Strangle Expiry Choice',
                 'Distance %', 'Strangle SL %', 'Straddle Deadline IST', 'Strangle Deadline IST',
                 '15:00 Net P&L', 'Parallel Net P&L', 'Change Net P&L', 'Status', 'Evidence']
EVIDENCE = ('Historical minute-open deadline exits; minute high >= original SL uses threshold paper fill; '
            'first crossing time is candle start, not tick execution; 09:30 <= premium window < deadline; '
            '15:00 baseline preserved; same entry and quantity; no live orders')


def records(values):
    return [dict(zip(values[0], row)) for row in values[1:] if row] if values else []


def parsed_day(value):
    for fmt in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y'):
        try:
            return datetime.strptime(str(value)[:10], fmt).date()
        except ValueError:
            pass
    raise ValueError('Invalid session or expiry date')


def deadline(session, expiry):
    session, expiry = parsed_day(session), parsed_day(expiry)
    if expiry < session:
        raise ValueError('Contract expired before session')
    return '15:15' if expiry == session else '15:30'


def number(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError('Non-finite numeric value')
    return result


def source_scenarios(sheets, session):
    summaries = {(r.get('Date'), r.get('Expiry Choice')): r
                 for r in records(sheets['Straddle Fixed Summary'])}
    output = []
    for family, tab in [('Fixed Entry', 'Straddle Fixed Logs'), ('Short Strangle', 'Short Strangle Logs')]:
        for r in records(sheets[tab]):
            if r.get('Date') != session:
                continue
            if r.get('Status') != 'COMPLETED':
                raise ValueError(f'{family}: session baseline incomplete')
            fixed = family == 'Fixed Entry'
            sl = int(number(r['SL %']))
            row = {'day': session, 'family': family, 'choice': r['Expiry Choice'],
                   'expiry': parsed_day(r['Expiry']).isoformat(), 'sl': sl,
                   'distance': '' if fixed else number(r['Distance %']),
                   'quantity': 65 if fixed else int(number(r['Quantity']))}
            row['deadline'] = deadline(session, row['expiry'])
            row['id'] = f"{session}|{family}|{row['choice']}|{row['distance']}|{sl}"
            baseline = summaries[(session, row['choice'])][f'{sl}% Profit'] if fixed else r['Net P&L']
            row['baseline'] = number(baseline)
            for side in ('CE', 'PE'):
                entry = number(r[f'{side} Entry'])
                exit_price = number(r[f'{side} Exit Price' if fixed else f'{side} Exit'])
                if min(entry, exit_price) <= 0:
                    raise ValueError('Missing baseline leg price')
                reason = str(r[f'{side} Exit Reason'])
                stopped = ('STOP LOSS' in reason.upper() or reason.upper().startswith('SL ')
                           or (fixed and str(r.get(f'{side} SL Hit')).upper() == 'HIT'))
                if not stopped and not reason.startswith('15:00 EXIT'):
                    raise ValueError('Unrecognized baseline exit reason')
                row[side] = {'symbol': r[f'{side} Symbol'], 'entry': entry,
                             'stop': number(r[f'{side} Stop Price' if fixed else f'{side} Stop']),
                             'baseline_exit': exit_price, 'stopped': stopped,
                             'baseline_time': r[f'{side} Exit Time'], 'baseline_reason': reason}
            output.append(row)
    if len(output) != 108 or len({r['id'] for r in output}) != 108:
        raise ValueError(f'Expected 108 unique complete scenarios; found {len(output)}')
    for family, expected in [('Fixed Entry', 27), ('Short Strangle', 81)]:
        selected = [r for r in output if r['family'] == family]
        if len(selected) != expected or {r['sl'] for r in selected} != set(range(10, 51, 5)):
            raise ValueError('Incomplete strategy/stop coverage')
    return output


def normalize_bars(candles, session):
    result = {}
    for row in candles:
        at = datetime.fromtimestamp(row[0], IST)
        if at.date().isoformat() != session:
            continue
        if at.second or not 0 < row[3] <= min(row[1], row[4]) <= max(row[1], row[4]) <= row[2]:
            raise ValueError('Invalid minute candle')
        clock = at.strftime('%H:%M')
        if clock in result and result[clock][:5] != row[:5]:
            raise ValueError('Conflicting OHLC at duplicate timestamp')
        result[clock] = row
    return result


def window_clocks(end):
    start = datetime.strptime('09:30', '%H:%M')
    count = int((datetime.strptime(end, '%H:%M') - start).total_seconds() / 60)
    return [(start + timedelta(minutes=i)).strftime('%H:%M') for i in range(count)]


def replay_leg(leg, bars, end):
    required = window_clocks(end)
    if (set(required) | {end}) - bars.keys():
        raise ValueError(f'Incomplete candle coverage through {end}')
    high = max(bars[c][2] for c in required)
    low = min(bars[c][3] for c in required)
    if leg['stopped']:
        return leg['baseline_exit'], str(leg['baseline_time']), 'Baseline SL preserved', high, low, len(required)
    # Original baseline establishes no stop before 15:00; never reopen stopped legs.
    for clock in required:
        if clock >= '15:00' and bars[clock][2] >= leg['stop']:
            return leg['stop'], clock + ':00', 'SL threshold paper fill; historical minute high', high, low, len(required)
    return bars[end][1], end + ':00', 'Deadline historical minute-open paper fill', high, low, len(required)


def compare(scenarios, fetch):
    results = []
    for r in scenarios:
        exits = [replay_leg(r[s], fetch(r[s]['symbol']), r['deadline']) for s in ('CE', 'PE')]
        ce, pe = exits
        fees = total_charges(r['CE']['entry'], ce[0], r['PE']['entry'], pe[0], r['quantity'])
        net = round(sum(round(r[s]['entry'] - x[0], 2) for s, x in zip(('CE', 'PE'), exits)) * r['quantity'] - fees, 2)
        r = {**r, 'parallel': net, 'exits': exits}
        row = [r['id'], r['day'], r['family'], r['distance'], r['choice'], r['expiry'], r['sl'],
               r['deadline'] + ':00', r['CE']['symbol'], r['PE']['symbol'], r['quantity'],
               r['CE']['entry'], r['PE']['entry'], r['CE']['baseline_exit'], r['PE']['baseline_exit'],
               r['baseline'], ce[0], pe[0], ce[1], pe[1], ce[2], pe[2], fees, net,
               round(net-r['baseline'], 2), ce[3], ce[4], pe[3], pe[4], ce[5], pe[5], 'COMPLETED', EVIDENCE]
        results.append((r, row))
    multi = []
    for (f, _), (s, _) in product([x for x in results if x[0]['family'] == 'Fixed Entry'],
                                  [x for x in results if x[0]['family'] == 'Short Strangle']):
        baseline = round(f['baseline'] + s['baseline'], 2)
        net = round(f['parallel'] + s['parallel'], 2)
        multi.append([f"{f['id']}+{s['id']}", f['day'], f['choice'], f['sl'], s['choice'], s['distance'],
                      s['sl'], f['deadline']+':00', s['deadline']+':00', baseline, net,
                      round(net-baseline, 2), 'COMPLETED', EVIDENCE])
    return [row for _, row in results], multi


class History:
    def __init__(self, token, session, output):
        import requests
        self.http = requests.Session()
        token = token.strip()
        self.http.headers['Authorization'] = token if ':' in token else 'M2DACFCYUO-100:' + token
        self.day, self.output, self.cache = session, output, {}

    def __call__(self, symbol):
        if symbol in self.cache:
            return self.cache[symbol]
        path = self.output / ('history-' + symbol.replace(':', '_') + '.json')
        if path.exists():
            body = json.loads(path.read_text())
        else:
            for delay in (1.2, 5, 15):
                time.sleep(delay)
                response = self.http.get('https://api-t1.fyers.in/data/history', params={
                    'symbol': symbol, 'resolution': '1', 'date_format': '1',
                    'range_from': self.day, 'range_to': self.day, 'cont_flag': '0'}, timeout=30)
                if response.status_code != 429:
                    break
            try:
                body = response.json()
            except ValueError:
                raise RuntimeError(f'History HTTP {response.status_code}') from None
            if body.get('s') != 'ok':
                raise RuntimeError(f'History failed for {symbol}: code {body.get("code")}')
            path.write_text(json.dumps(body))
        self.cache[symbol] = normalize_bars(body['candles'], self.day)
        return self.cache[symbol]


def upsert(book, title, headers, rows, session):
    from sheet_retries import retry_reserved_io as retry
    import gspread
    try:
        ws = retry(lambda: book.worksheet(title))
    except gspread.WorksheetNotFound:
        ws = retry(lambda: book.add_worksheet(title, rows=max(1000, len(rows)+500), cols=len(headers)))
    existing = retry(lambda: ws.get(f'A1:B{ws.row_count}'))
    if existing and retry(lambda: ws.row_values(1)) != headers:
        raise ValueError(f'{title}: unexpected schema')
    old = [i for i, row in enumerate(existing, 1) if len(row)>1 and row[1] == session]
    if old and (len(old) != len(rows) or old != list(range(old[0], old[0]+len(old)))):
        raise ValueError(f'{title}: partial existing date block')
    start = old[0] if old else max(2, len(existing)+1)
    if ws.row_count < start+len(rows)-1:
        retry(lambda: ws.resize(rows=start+len(rows)+500))
    if not existing:
        retry(lambda: ws.update(range_name='A1', values=[headers], value_input_option='RAW'))
        retry(lambda: ws.freeze(rows=1, cols=2))
        retry(lambda: ws.format('1:1', {'backgroundColor': {'red':.12,'green':.15,'blue':.24},
                                      'textFormat': {'bold':True,'foregroundColor':{'red':1,'green':1,'blue':1}}}))
    retry(lambda: ws.update(range_name=f'A{start}', values=rows, value_input_option='RAW'))
    actual = retry(lambda: ws.get(f'A{start}:B{start+len(rows)-1}'))
    if [row[:2] for row in actual] != [row[:2] for row in rows]:
        raise RuntimeError('Published ID/date readback mismatch')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--session-date', default=os.getenv('SESSION_DATE') or datetime.now(IST).date().isoformat())
    parser.add_argument('--wait', action='store_true')
    parser.add_argument('--source-json', help='Saved baseline sources for recovery')
    parser.add_argument('--output', default='exit_comparison_output')
    parser.add_argument('--no-publish', action='store_true')
    args = parser.parse_args()
    session = parsed_day(args.session_date)
    if session < START or session > datetime.now(IST).date():
        raise ValueError('Comparison starts 2026-12-07; future sessions forbidden')
    ready = datetime.combine(session, datetime.strptime('15:35','%H:%M').time(), IST)
    if args.wait:
        while datetime.now(IST) < ready:
            time.sleep(min(30, (ready-datetime.now(IST)).total_seconds()))
    if datetime.now(IST) < ready:
        raise ValueError('Wait until 15:35 IST for completed deadline candles')
    output = Path(args.output); output.mkdir(parents=True, exist_ok=True)
    book = None
    if args.source_json:
        sheets = json.loads(Path(args.source_json).read_text())
    else:
        import gspread
        from google.oauth2.service_account import Credentials
        from sheet_retries import retry_reserved_io as retry
        credentials = Credentials.from_service_account_info(json.loads(os.environ['GOOGLE_SERVICE_ACCOUNT_JSON']),
                         scopes=['https://www.googleapis.com/auth/spreadsheets'])
        client = gspread.authorize(credentials); client.set_timeout((5,30)); book = client.open_by_key(BOOK)
        names = ['Straddle Fixed Summary', 'Straddle Fixed Logs', 'Short Strangle Logs']
        ranges = ["'Straddle Fixed Summary'!A1:CF2000", "'Straddle Fixed Logs'!A1:AF20000", "'Short Strangle Logs'!A1:AB20000"]
        # Respect existing grid extents; row counts grow as paper sessions accumulate.
        ranges = [f"'{name}'!A1:{end}{min(book.worksheet(name).row_count, cap)}"
                  for name,end,cap in zip(names,('CF','AF','AB'),(2000,20000,20000))]
        sheets = dict(zip(names, [x.get('values',[]) for x in retry(lambda: book.values_batch_get(ranges))['valueRanges']]))
    (output/'source.json').write_text(json.dumps(sheets))
    scenarios = source_scenarios(sheets, session.isoformat())
    logs, multi = compare(scenarios, History(os.environ['FYERS_ACCESS_TOKEN'], session.isoformat(), output))
    (output/'results.json').write_text(json.dumps({'headers':HEADERS,'rows':logs,'multi_headers':MULTI_HEADERS,'multi_rows':multi}))
    if not args.no_publish:
        if book is None:
            raise ValueError('Recovery source mode requires --no-publish')
        upsert(book, TITLE, HEADERS, logs, session.isoformat())
        upsert(book, MULTI_TITLE, MULTI_HEADERS, multi, session.isoformat())
    print(f'Validated {len(logs)} strategy comparisons and {len(multi)} Multi Strike comparisons for {session}')


if __name__ == '__main__':
    main()

