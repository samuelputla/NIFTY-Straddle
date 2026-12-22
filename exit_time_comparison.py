"""Read-only price replay for parallel exits; never changes 15:00 strategy rows."""
import argparse
import json
import math
import os
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from paper_option_charges import total_charges

IST = timezone(timedelta(hours=5, minutes=30))
BOOK = '1yWpG7oLIpdT7MeX9yRQb6c1jTKXcfCDt4mH_x6mpeWI'
START = date(2026, 12, 7)
TITLE = 'Exit Time Comparison'
HEADERS = ['Event ID', 'Date', 'Strategy', 'Distance %', 'Expiry Choice', 'Expiry', 'SL %',
           'Parallel Deadline IST', 'CE Symbol', 'PE Symbol', 'Quantity', 'CE Entry', 'PE Entry',
           '15:00 CE Exit', '15:00 PE Exit', '15:00 Net P&L', 'Parallel CE Exit', 'Parallel PE Exit',
           'Parallel CE Exit Time IST', 'Parallel PE Exit Time IST', 'Parallel CE Reason', 'Parallel PE Reason',
           'Parallel Charges INR', 'Parallel Net P&L', 'Change Net P&L',
           'CE Window High', 'CE Window Low', 'PE Window High', 'PE Window Low',
           'CE Window Minutes', 'PE Window Minutes', 'Status', 'Evidence']
# The dashboard reads the columns above, so they stay as they are. Every row also
# carries both later exits side by side with the 15:00 baseline (added 22 Dec 2026).
LEGACY_HEADERS = list(HEADERS)
EXIT_TIMES = ('15:15', '15:30')
EXIT_FIELDS = ('CE Exit', 'PE Exit', 'CE Exit Time IST', 'PE Exit Time IST', 'CE Reason', 'PE Reason',
               'Charges INR', 'Net P&L', 'Change Net P&L')
HEADERS = LEGACY_HEADERS + [f'{t} {field}' for t in EXIT_TIMES for field in EXIT_FIELDS]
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


class Bars(dict):
    """Minute bars keyed HH:MM; `conflicts` holds minutes FYERS returned twice with different OHLC.

    `ranges` keeps, for each conflicting minute, the widest high/low across its duplicates.
    """
    conflicts = frozenset()
    ranges = {}


def normalize_bars(candles, session):
    result, conflicts, ranges = Bars(), set(), {}
    for row in candles:
        at = datetime.fromtimestamp(row[0], IST)
        if at.date().isoformat() != session:
            continue
        if at.second or not 0 < row[3] <= min(row[1], row[4]) <= max(row[1], row[4]) <= row[2]:
            raise ValueError('Invalid minute candle')
        clock = at.strftime('%H:%M')
        if clock in conflicts:
            high, low = ranges[clock]
            ranges[clock] = (max(high, row[2]), min(low, row[3]))
            continue
        if clock in result and result[clock][:5] != row[:5]:
            ranges[clock] = (max(result[clock][2], row[2]), min(result[clock][3], row[3]))
            # Unusable minute: dropped here; replay_leg refuses it if the window needs it.
            conflicts.add(clock)
            del result[clock]
            continue
        result[clock] = row
    result.conflicts = frozenset(conflicts)
    result.ranges = ranges
    return result


def window_clocks(end):
    start = datetime.strptime('09:30', '%H:%M')
    count = int((datetime.strptime(end, '%H:%M') - start).total_seconds() / 60)
    return [(start + timedelta(minutes=i)).strftime('%H:%M') for i in range(count)]


def replay_leg(leg, bars, end, expiry_day=False):
    required = window_clocks(end)
    # An expiring contract stops trading at 15:30, so there is no 15:30 candle to
    # open at; its 15:30 exit uses the close of the last (15:29) minute instead.
    settle = expiry_day and end == '15:30'
    needed = set(required) if settle else set(required) | {end}
    conflicts = needed & set(getattr(bars, 'conflicts', ()))
    # Exits and post-15:00 stop checks need one clean price per minute. Before 15:00 a
    # duplicate only feeds the window high/low, so the widest of the duplicates is used.
    clash = sorted(c for c in conflicts if c >= '15:00')
    if clash:
        raise ValueError('Conflicting OHLC at duplicate timestamp ' + ', '.join(clash))
    if needed - bars.keys() - conflicts:
        raise ValueError(f'Incomplete candle coverage through {end}')
    ranges = getattr(bars, 'ranges', {})
    spans = [ranges[c] if c in conflicts else (bars[c][2], bars[c][3]) for c in required]
    high = max(h for h, _ in spans)
    low = min(l for _, l in spans)
    if leg['stopped']:
        return leg['baseline_exit'], str(leg['baseline_time']), 'Baseline SL preserved', high, low, len(required)
    # Original baseline establishes no stop before 15:00; never reopen stopped legs.
    for clock in required:
        if clock >= '15:00' and bars[clock][2] >= leg['stop']:
            return leg['stop'], clock + ':00', 'SL threshold paper fill; historical minute high', high, low, len(required)
    if settle:
        return bars['15:29'][4], '15:30:00', 'Expiry-day 15:29 minute close paper fill (contract settles 15:30)', high, low, len(required)
    return bars[end][1], end + ':00', 'Deadline historical minute-open paper fill', high, low, len(required)


def exit_at(r, fetch, end):
    expiry_day = r['expiry'] == r['day']
    exits = [replay_leg(r[s], fetch(r[s]['symbol']), end, expiry_day) for s in ('CE', 'PE')]
    fees = total_charges(r['CE']['entry'], exits[0][0], r['PE']['entry'], exits[1][0], r['quantity'])
    net = round(sum(round(r[s]['entry'] - x[0], 2) for s, x in zip(('CE', 'PE'), exits)) * r['quantity'] - fees, 2)
    return exits, fees, net


def duplicate_note(r, fetch):
    notes = []
    for side in ('CE', 'PE'):
        early = sorted(c for c in getattr(fetch(r[side]['symbol']), 'conflicts', ()) if '09:30' <= c < '15:00')
        if early:
            notes.append(f"{side} duplicate source prices at {', '.join(early)} (widest high/low used; exits unaffected)")
    return ('; ' + '; '.join(notes)) if notes else ''


def compare(scenarios, fetch):
    results = []
    for r in scenarios:
        exits, fees, net = exit_at(r, fetch, r['deadline'])
        ce, pe = exits
        later = []
        for end in EXIT_TIMES:
            t_exits, t_fees, t_net = (exits, fees, net) if end == r['deadline'] else exit_at(r, fetch, end)
            t_ce, t_pe = t_exits
            later += [t_ce[0], t_pe[0], t_ce[1], t_pe[1], t_ce[2], t_pe[2], t_fees, t_net, round(t_net-r['baseline'], 2)]
        r = {**r, 'parallel': net, 'exits': exits}
        row = [r['id'], r['day'], r['family'], r['distance'], r['choice'], r['expiry'], r['sl'],
               r['deadline'] + ':00', r['CE']['symbol'], r['PE']['symbol'], r['quantity'],
               r['CE']['entry'], r['PE']['entry'], r['CE']['baseline_exit'], r['PE']['baseline_exit'],
               r['baseline'], ce[0], pe[0], ce[1], pe[1], ce[2], pe[2], fees, net,
               round(net-r['baseline'], 2), ce[3], ce[4], pe[3], pe[4], ce[5], pe[5], 'COMPLETED',
               EVIDENCE + duplicate_note(r, fetch)] + later
        results.append((r, row))
    return [row for _, row in results]


def candle_day(body):
    candles = body.get('candles') or []
    return datetime.fromtimestamp(candles[0][0], IST).date().isoformat() if candles else None


class History:
    def __init__(self, token, session, output, restored=None, expired_budget=0):
        import requests
        self.http = requests.Session()
        token = token.strip()
        self.http.headers['Authorization'] = token if ':' in token else 'M2DACFCYUO-100:' + token
        self.token = token
        self.day, self.output, self.cache = session, output, {}
        self.restored = Path(restored) if restored else None
        self.expired_budget, self.expired_used = expired_budget, 0

    def restored_body(self, symbol):
        """Candles saved by an earlier run's artifact for this same session date."""
        if not self.restored:
            return None
        for path in sorted(self.restored.rglob('history-' + symbol.replace(':', '_') + '.json')):
            body = json.loads(path.read_text())
            if body.get('s') == 'ok' and candle_day(body) == self.day:
                return body
        return None

    def expired_body(self, symbol):
        """FYERS expired-contract minute data, limited by a daily request budget."""
        if self.expired_used >= self.expired_budget:
            return None
        self.expired_used += 1
        from fyers_apiv3 import fyersModel
        client_id, token = self.token.split(':', 1) if ':' in self.token else ('M2DACFCYUO-100', self.token)
        fyers = fyersModel.FyersModel(client_id=client_id, token=token, is_async=False, log_path='')
        body = fyers.fno_historical_data({'symbol': symbol, 'resolution': '1', 'date_format': '1',
                                          'range_from': self.day, 'range_to': self.day})
        if body.get('s') != 'ok':
            return None
        names = body.get('columns')
        if names:
            idx = {name: i for i, name in enumerate(names)}
            body = {'s': 'ok', 'candles': [[c[idx[k]] for k in ('timestamp', 'open', 'high', 'low', 'close', 'volume')]
                                           for c in body.get('candles') or []]}
        return body

    def __call__(self, symbol):
        if symbol in self.cache:
            return self.cache[symbol]
        path = self.output / ('history-' + symbol.replace(':', '_') + '.json')
        if path.exists():
            body = json.loads(path.read_text())
        elif (restored := self.restored_body(symbol)) is not None:
            body = restored
            path.write_text(json.dumps(body))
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
            if body.get('s') != 'ok' or not body.get('candles'):
                expired = self.expired_body(symbol)
                if expired is None:
                    raise RuntimeError(f'History failed for {symbol}: code {body.get("code")} '
                                       f'(expired-data requests used {self.expired_used}/{self.expired_budget})')
                body = expired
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
    current = retry(lambda: ws.row_values(1)) if existing else []
    if existing and current != headers:
        if current != headers[:len(current)]:
            raise ValueError(f'{title}: unexpected schema')
        # Older tab with fewer columns: add the new headers on the right, keep every row.
        if ws.col_count < len(headers):
            retry(lambda: ws.resize(cols=len(headers)))
        retry(lambda: ws.update(range_name='A1', values=[headers], value_input_option='RAW'))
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
    parser.add_argument('--restored', help='Folder of earlier comparison artifacts to reuse saved candles from')
    parser.add_argument('--expired-budget', type=int, default=int(os.getenv('EXPIRED_BUDGET') or 0),
                        help='Max FYERS expired-contract data requests (Standard plan allows 10/day)')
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
    history = History(os.environ['FYERS_ACCESS_TOKEN'], session.isoformat(), output, args.restored, args.expired_budget)
    logs = compare(scenarios, history)
    (output/'results.json').write_text(json.dumps({'headers':HEADERS,'rows':logs}))
    if not args.no_publish:
        if book is None:
            raise ValueError('Recovery source mode requires --no-publish')
        upsert(book, TITLE, HEADERS, logs, session.isoformat())
    print(f'Validated {len(logs)} strategy comparisons for {session} '
          f'(expired-data requests used {history.expired_used}/{history.expired_budget})')


if __name__ == '__main__':
    main()



