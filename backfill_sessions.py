"""Backfill missed Fixed Entry straddle and Short Strangle sessions from FYERS 1-minute candles.

Paper research only: read-only FYERS data methods, no order client.

Rules match the live collectors as closely as minute data allows:
  * spot = NIFTY 09:30 one-minute candle OPEN
  * Fixed Entry ATM = nearest 100 (half up); Short Strangle strikes from engine.strikes
  * entry = each contract's 09:30 candle OPEN
  * a leg stops at round(entry * (1 + SL/100), 2) when any minute HIGH from 09:30
    through 14:59 reaches it (threshold paper fill, candle minute as time)
  * surviving legs exit at the 15:00 candle OPEN
  * charges = FYERS Standard option charges estimate (paper_option_charges)
Rows are labelled "HISTORICAL BACKFILL - FYERS 1m OHLC" so they stay distinguishable
from live observations. Missing candles never become prices: such scenarios stay
unfilled and are reported.

Usage (GitHub Actions, see .github/workflows/backfill.yml):
    python backfill_sessions.py --dates 2026-12-09,2026-12-10 --strategies fixed,strangle --mode preview
    python backfill_sessions.py ... --mode write
"""
import argparse
import csv
import io
import json
import os
import urllib.request
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo

from market_calendar import session_allowed
from paper_option_charges import MODEL, total_charges
from short_strangle import engine as strangle

IST = ZoneInfo('Asia/Kolkata')
CLIENT_ID = os.getenv('FYERS_CLIENT_ID', 'M2DACFCYUO-100').strip()
BOOK = '1yWpG7oLIpdT7MeX9yRQb6c1jTKXcfCDt4mH_x6mpeWI'
INDEX = 'NSE:NIFTY50-INDEX'
VIX = 'NSE:INDIAVIX-INDEX'
QTY = 65
LEVELS = tuple(range(10, 51, 5))
CHOICES = ('Current Week', 'Next Week', 'Monthly')
RUN_TYPE = 'HISTORICAL BACKFILL - FYERS 1m OHLC'
FIXED_SUMMARY, FIXED_LOGS = 'Straddle Fixed Summary', 'Straddle Fixed Logs'
OUT = Path('backfill_output')
MONTH_CODE = {10: 'O', 11: 'N', 12: 'D'}
MAX_GAP = 10  # minute bars a liquid ATM leg may lack before the session is rejected


# ---------------------------------------------------------------- rules (pure)

def atm_100(spot):
    return int((Decimal(str(spot)) / 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP)) * 100


def stop_level(entry, pct):
    return round(entry * (1 + pct / 100), 2)


def minute(day, hhmm):
    return datetime.fromisoformat(f'{day}T{hhmm}:00+05:30')


def session_bars(bars, day):
    """bars: {datetime: (o,h,l,c,v,oi)} -> entry, path (09:30..14:59), exit."""
    entry = bars.get(minute(day, '09:30'))
    exit_ = bars.get(minute(day, '15:00'))
    start, end = minute(day, '09:30'), minute(day, '14:59')
    path = sorted((t, b) for t, b in bars.items() if start <= t <= end)
    expected = int((end - start).total_seconds() // 60) + 1
    return entry, path, exit_, expected


def simulate_leg(entry_price, path, exit_open, pct):
    """Return (exit_price, exit_time 'HH:MM:SS', reason, hit)."""
    stop = stop_level(entry_price, pct)
    for t, bar in path:
        if bar[1] >= stop:
            return stop, t.strftime('%H:%M:%S'), 'SL', True
    return exit_open, '15:00:00', '15:00 EXIT', False


def weekly_expiries(first, last):
    """NIFTY weekly expiries are Tuesdays; shift to the previous session on a holiday."""
    out, d = [], first
    while d <= last:
        if d.weekday() == 1:
            e = d
            while not session_allowed(e.isoformat())[0] and e > first - timedelta(days=7):
                e -= timedelta(days=1)
            out.append(e)
        d += timedelta(days=1)
    return out


def expiry_map(day, weeklies, monthlies):
    later = [e for e in sorted(set(weeklies) | set(monthlies)) if e >= day]
    months = [e for e in sorted(monthlies) if e >= day]
    if len(later) < 2 or not months:
        raise RuntimeError(f'{day}: cannot determine current/next/monthly expiries')
    return {'Current Week': later[0], 'Next Week': later[1], 'Monthly': months[0]}


def built_symbol(expiry, strike, side, monthly):
    yy = expiry.strftime('%y')
    if monthly:
        return f'NSE:NIFTY{yy}{expiry.strftime("%b").upper()}{strike}{side}'
    code = MONTH_CODE.get(expiry.month, str(expiry.month))
    return f'NSE:NIFTY{yy}{code}{expiry.day:02d}{strike}{side}'


# ---------------------------------------------------------------- data access

class Data:
    def __init__(self, token, expired_budget):
        from fyers_apiv3 import fyersModel
        self.fyers = fyersModel.FyersModel(client_id=CLIENT_ID, token=token, is_async=False, log_path='')
        self.cache = {}
        self.expired_budget = expired_budget
        self.expired_used = 0
        self.log = []
        (OUT / 'raw').mkdir(parents=True, exist_ok=True)

    def _save(self, symbol, source, body):
        name = symbol.replace(':', '_') + '.' + source + '.json'
        (OUT / 'raw' / name).write_text(json.dumps(body), encoding='utf-8')

    @staticmethod
    def _bars(candles, columns=None):
        out = {}
        idx = {name: i for i, name in enumerate(columns)} if columns else None
        for c in candles or []:
            if idx:
                t, o, h, l, cl, v = (c[idx[k]] for k in ('timestamp', 'open', 'high', 'low', 'close', 'volume'))
                oi = c[idx['open_interest']] if 'open_interest' in idx else None
            else:
                t, o, h, l, cl, v = c[:6]
                oi = c[6] if len(c) > 6 else None
            at = datetime.fromtimestamp(float(t), IST).replace(second=0, microsecond=0)
            out[at] = (float(o), float(h), float(l), float(cl), v, oi)
        return out

    def minutes(self, symbol, first, last, option=False):
        key = (symbol, first, last)
        if key in self.cache:
            return self.cache[key]
        body = self.fyers.history({'symbol': symbol, 'resolution': '1', 'date_format': '1',
                                   'range_from': first.isoformat(), 'range_to': last.isoformat(),
                                   'cont_flag': '1', 'oi_flag': '1'})
        source = 'history'
        bars = self._bars(body.get('candles')) if body.get('s') == 'ok' else {}
        if not bars and option:
            if self.expired_used >= self.expired_budget:
                self.log.append(f'{symbol}: no active history; expired-data budget used up')
                self.cache[key] = {}
                return {}
            self.expired_used += 1
            body = self.fyers.fno_historical_data({'symbol': symbol, 'resolution': '1', 'date_format': '1',
                                                   'range_from': first.isoformat(), 'range_to': last.isoformat(),
                                                   'include_oi': '1'})
            source = 'expired'
            bars = self._bars(body.get('candles'), body.get('columns')) if body.get('s') == 'ok' else {}
        self._save(symbol, source, body)
        self.log.append(f'{symbol}: {source} {"ok" if bars else "unavailable"} '
                        f'({len(bars)} bars; code {body.get("code")}, {str(body.get("message", ""))[:80]})')
        self.cache[key] = bars
        return bars

    def daily(self, symbol, first, last):
        body = self.fyers.history({'symbol': symbol, 'resolution': 'D', 'date_format': '1',
                                   'range_from': first.isoformat(), 'range_to': last.isoformat(), 'cont_flag': '1'})
        out = {}
        for c in body.get('candles') or []:
            out[datetime.fromtimestamp(float(c[0]), IST).date()] = tuple(float(x) for x in c[1:5])
        return out


def master_contracts():
    req = urllib.request.Request('https://public.fyers.in/sym_details/NSE_FO.csv',
                                 headers={'User-Agent': 'NiftyPaperResearch'})
    with urllib.request.urlopen(req, timeout=30) as response:
        text = response.read().decode('utf-8-sig')
    contracts, monthly = {}, set()
    for f in csv.reader(io.StringIO(text)):
        if len(f) < 17 or f[13] != 'NIFTY':
            continue
        expiry = datetime.fromtimestamp(int(f[8]), IST).date()
        if f[16] in ('CE', 'PE'):
            contracts.setdefault(expiry, {})[(int(float(f[15])), f[16])] = f[9]
        elif f[9].endswith('FUT'):
            monthly.add(expiry)
    return contracts, monthly


class Symbols:
    def __init__(self, contracts, monthly):
        self.contracts, self.monthly = contracts, set(monthly)

    def get(self, expiry, strike, side):
        listed = self.contracts.get(expiry, {}).get((strike, side))
        return listed or built_symbol(expiry, strike, side, expiry in self.monthly)


# ---------------------------------------------------------------- fixed entry

def fixed_session(day, choice, expiry, spot, vix, prev, day_open, ce_bars, pe_bars, symbols, now):
    """Return (summary dict by header, [log rows by header]) or (None, reason)."""
    strike = atm_100(spot)
    ce_sym, pe_sym = symbols.get(expiry, strike, 'CE'), symbols.get(expiry, strike, 'PE')
    legs, gaps = {}, {}
    for side, bars in (('CE', ce_bars), ('PE', pe_bars)):
        entry, path, exit_, expected = session_bars(bars, day.isoformat())
        if not entry or not exit_ or len(path) < expected - MAX_GAP:
            return None, f'{choice} {side} {strike}: candles incomplete ({len(path)}/{expected} path, entry={bool(entry)}, exit={bool(exit_)})'
        gaps[side] = expected - len(path)
        window = [b for _, b in path] + [exit_]
        legs[side] = dict(symbol=ce_sym if side == 'CE' else pe_sym, entry=entry[0], exit_open=exit_[0],
                          path=path, high=max(b[1] for b in window), low=min(b[2] for b in window),
                          oi=entry[5])
    d = day.isoformat()
    exp_txt = expiry.strftime('%d-%m-%Y')
    dte = (expiry - day).days
    ce_oi, pe_oi = legs['CE']['oi'], legs['PE']['oi']
    ratio = round(pe_oi / ce_oi, 4) if ce_oi else ''
    bias = ('Bearish' if ratio < 1 else 'Bullish' if ratio > 1 else 'Neutral') if ratio != '' else 'N/A'
    gap = 'Gap Up' if day_open > prev[3] else 'Gap Down' if day_open < prev[3] else 'Flat'
    s = {'Date': d, 'Vix at 09:30 AM': vix, 'Prev. Day High': prev[1], 'Prev. Day Low': prev[2],
         'Prev. Day closing': prev[3], 'Day Opening': day_open, 'Gap up/Gap Down': gap,
         'CE IO': ce_oi or '', 'PE IO': pe_oi or '', 'PE/CE': ratio, 'Market Bias': bias,
         'Strike': strike, 'Expiry': exp_txt,
         'CE Entry Price': legs['CE']['entry'], 'PE Entry Price': legs['PE']['entry'],
         'Day CE High Premium': legs['CE']['high'], 'Day CE Low Premium': legs['CE']['low'],
         'Day PE High Premium': legs['PE']['high'], 'Day PE Low Premium': legs['PE']['low'],
         'CE Exit Price': legs['CE']['exit_open'], 'PE Exit Price': legs['PE']['exit_open'],
         'Entry Quote Request Started At (IST)': '',
         'Entry Snapshot Retrieved At (IST)': f'{d} 09:30:00 (candle start)',
         'CE LTP Last Trade Time (IST)': '', 'PE LTP Last Trade Time (IST)': '',
         'OI Snapshot Retrieved At (IST)': f'{d} 09:30:00 (candle start)',
         'OI Snapshot Status': 'FYERS historical 09:30 minute candle OI; exact opening-tick timing unverified',
         'OI Strike Scope': 'SELECTED ATM CE/PE CONTRACTS ONLY; not aggregate option-chain OI',
         'Entry Data Status': (f'FYERS 1m OHLC backfill; imported {now}; NIFTY 09:30 spot {spot}; '
                               f'exact 09:30 OPEN / 15:00 OPEN; missing minute bars CE {gaps["CE"]} PE {gaps["PE"]} of 330; '
                               'threshold fills; 65 units; '
                               f'{MODEL}; zero extra slippage; OI selected ATM candle only, not aggregate chain; '
                               'minute timestamps are not tick fills'),
         'Run Status': 'COMPLETED', 'VIX Snapshot Retrieved At (IST)': f'{d} 09:30:00 (candle start)',
         'Weekday': day.strftime('%A'), 'Gap %': round((day_open - prev[3]) / prev[3] * 100, 4),
         'CE OI Contracts': round(ce_oi / QTY) if ce_oi else '', 'PE OI Contracts': round(pe_oi / QTY) if pe_oi else '',
         'OI Lot Size': QTY, 'OI Unit Basis': 'FYERS raw quantities / 65 units per contract; historical NSE match not verified',
         'DTE': dte, 'Expiry Choice': choice}
    logs = []
    for pct in LEVELS:
        res = {}
        for side in ('CE', 'PE'):
            leg = legs[side]
            price, at, reason, hit = simulate_leg(leg['entry'], leg['path'], leg['exit_open'], pct)
            res[side] = (price, at, reason, hit, round(leg['entry'] - price, 2), stop_level(leg['entry'], pct))
        charges = total_charges(legs['CE']['entry'], res['CE'][0], legs['PE']['entry'], res['PE'][0], QTY)
        profit = round((res['CE'][4] + res['PE'][4]) * QTY - charges, 2)
        s[f'{pct}% Profit'] = profit
        for side in ('CE', 'PE'):
            price, at, reason, hit, net, stop = res[side]
            s[f'{pct}% {side} Net'] = net
            s[f'{pct}% {side} SL'] = f'HIT @ {stop:.2f}; candle {at}' if hit else f'NOT HIT; level {stop:.2f}'
        logs.append({'Date': d, 'Entry Time': '09:30:00', 'NIFTY Spot': spot, 'India VIX': vix, 'ATM': strike,
                     'Expiry': exp_txt, 'SL %': pct, 'CE Symbol': legs['CE']['symbol'], 'PE Symbol': legs['PE']['symbol'],
                     **{f'{side} {k}': v for side in ('CE', 'PE') for k, v in (
                         ('Entry', legs[side]['entry']), ('Stop Price', res[side][5]),
                         ('SL Hit', 'HIT' if res[side][3] else 'NOT HIT'), ('Hit Time', res[side][1] if res[side][3] else ''),
                         ('Exit Price', res[side][0]), ('Exit Time', res[side][1]),
                         ('Exit Reason', res[side][2]), ('P&L', res[side][4]))},
                     'Total P&L': round(res['CE'][4] + res['PE'][4], 2), 'Status': 'COMPLETED', 'Last Update': now,
                     'Run Type': RUN_TYPE, 'Weekday': day.strftime('%A'), 'DTE': dte, 'Expiry Choice': choice})
    return (s, logs), None


# ---------------------------------------------------------------- short strangle

def strangle_session(day, spot, expiries, symbols, bars_for):
    """Run the live engine over minute candles. Returns (scenarios, problems)."""
    d = day.isoformat()
    at_entry = f'{d}T09:30:00+05:30'
    contracts = {}
    for choice, expiry in expiries.items():
        for distance in strangle.DISTANCES:
            ce, pe = strangle.strikes(spot, distance)
            for strike, side in ((ce, 'CE'), (pe, 'PE')):
                contracts.setdefault(expiry.isoformat(), {})[(strike, side)] = symbols.get(expiry, strike, side)
    scenarios = strangle.make_scenarios(d, spot, at_entry, {c: e.isoformat() for c, e in expiries.items()}, contracts)
    problems, sessions = [], {}
    for sym in sorted({s for sc in scenarios for s in sc.symbols.values()}):
        entry, path, exit_, expected = session_bars(bars_for(sym), d)
        if not entry or not exit_ or len(path) < expected:
            problems.append(f'{sym}: candles incomplete ({len(path)}/{expected})')
        sessions[sym] = (entry, path, exit_)
    for sc in scenarios:
        if any(sessions[s][0] is None or sessions[s][2] is None for s in sc.symbols.values()):
            sc.issue('Backfill: FYERS minute candles unavailable for this contract')
            continue
        if any(len(sessions[s][1]) < 330 for s in sc.symbols.values()):
            sc.issue('Backfill: incomplete minute candles; stop path unverified')
        sc.enter({s: sessions[s][0][0] for s in sc.symbols.values()}, at_entry)
        merged = sorted((t, s, b[1]) for s in sc.symbols.values() for t, b in sessions[s][1])
        for t, sym, high in merged:
            sc.tick(sym, high, t.isoformat())
        sc.finish({s: sessions[s][2][0] for s in sc.symbols.values()}, f'{d}T15:00:00+05:30')
        sc.issue(f'{RUN_TYPE}: 09:30 OPEN entry, minute-high threshold stops, 15:00 OPEN exit; minute times are not tick fills')
    return scenarios, problems


# ---------------------------------------------------------------- sheet writing

def write_fixed(book, results):
    summary_ws, logs_ws = book.worksheet(FIXED_SUMMARY), book.worksheet(FIXED_LOGS)
    summary, logs = summary_ws.get_all_values(), logs_ws.get_all_values()
    sh, lh = summary[0], logs[0]
    key_i = (sh.index('Date'), sh.index('Expiry Choice'))
    updates, appends, log_appends = [], [], []
    existing_logs = {(r[0], r[lh.index('Expiry Choice')], r[lh.index('SL %')]) for r in logs[1:] if r}
    for (s, rows) in results:
        values = [s.get(h, '') for h in sh]
        match = [i for i, r in enumerate(summary[1:], start=2)
                 if len(r) > max(key_i) and r[key_i[0]] == s['Date'] and r[key_i[1]] == s['Expiry Choice']]
        if match:
            row = summary[match[0] - 1]
            if row[sh.index('Run Status')] == 'COMPLETED' and 'backfill' not in row[sh.index('Entry Data Status')].lower():
                raise RuntimeError(f"{s['Date']} {s['Expiry Choice']}: existing COMPLETED row; refusing to overwrite")
            updates.append({'range': f'A{match[0]}', 'values': [values]})
        else:
            appends.append(values)
        for r in rows:
            if (r['Date'], r['Expiry Choice'], str(r['SL %'])) in existing_logs:
                raise RuntimeError(f"{r['Date']} {r['Expiry Choice']} {r['SL %']}%: log row already exists")
            log_appends.append([r.get(h, '') for h in lh])
    if updates:
        summary_ws.batch_update(updates, value_input_option='RAW')
    if appends:
        summary_ws.append_rows(appends, value_input_option='RAW')
    if log_appends:
        logs_ws.append_rows(log_appends, value_input_option='RAW')
    return len(updates), len(appends), len(log_appends)


def write_strangle(book, scenarios):
    summary_ws, logs_ws = book.worksheet(strangle.SUMMARY), book.worksheet(strangle.LOGS)
    summary, logs = summary_ws.get_all_values(), logs_ws.get_all_values()
    log_rows = {r[0]: i for i, r in enumerate(logs[1:], start=2) if r}
    sum_rows = {(r[0], r[1], r[2]): i for i, r in enumerate(summary[1:], start=2) if len(r) > 2}
    updates_l, updates_s, appends_l, appends_s = [], [], [], []
    for sc in scenarios:
        row = sc.row()
        i = log_rows.get(row[0])
        if i:
            old = logs[i - 1]
            if old[strangle.HEADERS.index('Status')] == 'COMPLETED' and RUN_TYPE not in old[strangle.HEADERS.index('Coverage Notes')]:
                raise RuntimeError(f'{row[0]}: existing COMPLETED row; refusing to overwrite')
            updates_l.append({'range': f'A{i}', 'values': [row]})
        else:
            appends_l.append(row)
    by_day = {}
    for sc in scenarios:
        by_day.setdefault(sc.day, []).append(sc)
    for day_scenarios in by_day.values():
        for row in strangle.summary_rows(day_scenarios):
          key = (row[0], str(row[1]), row[2])
          i = sum_rows.get(key)
          if i:
              old = summary[i - 1]
              if old[4] == 'COMPLETED' and RUN_TYPE not in (old[14] if len(old) > 14 else ''):
                  raise RuntimeError(f'{key}: existing COMPLETED summary; refusing to overwrite')
              updates_s.append({'range': f'A{i}', 'values': [row]})
          else:
              appends_s.append(row)
    if updates_l:
        logs_ws.batch_update(updates_l, value_input_option='RAW')
    if appends_l:
        logs_ws.append_rows(appends_l, value_input_option='RAW')
    if updates_s:
        summary_ws.batch_update(updates_s, value_input_option='RAW')
    if appends_s:
        summary_ws.append_rows(appends_s, value_input_option='RAW')
    return len(updates_l) + len(appends_l), len(updates_s) + len(appends_s)


# ---------------------------------------------------------------- main

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--dates', required=True, help='comma-separated YYYY-MM-DD')
    p.add_argument('--strategies', default='fixed,strangle')
    p.add_argument('--mode', choices=('preview', 'write'), default='preview')
    p.add_argument('--expired-budget', type=int, default=10, help='max expired-contract data requests')
    a = p.parse_args()
    days = sorted(date.fromisoformat(x.strip()) for x in a.dates.split(',') if x.strip())
    for d in days:
        ok, reason = session_allowed(d.isoformat())
        if not ok:
            raise SystemExit(f'{d}: not a trading session ({reason})')
    strategies = {s.strip() for s in a.strategies.split(',')}
    token = os.environ.get('FYERS_ACCESS_TOKEN', '').strip()
    if not token:
        raise SystemExit('FYERS_ACCESS_TOKEN missing')
    now = datetime.now(IST).isoformat(timespec='seconds')
    OUT.mkdir(exist_ok=True)

    data = Data(token, a.expired_budget)
    contracts, monthly = master_contracts()
    first, last = days[0], days[-1]
    weeklies = weekly_expiries(first, last + timedelta(days=40))
    monthlies = set(monthly) | {e for e in weeklies if (e + timedelta(days=7)).month != e.month}
    symbols = Symbols(contracts, monthlies)
    index = data.minutes(INDEX, first, last)
    vix = data.minutes(VIX, first, last)
    daily = data.daily(INDEX, first - timedelta(days=10), last)

    report, fixed_results, strangle_all, problems = [], [], [], []
    for day in days:
        d = day.isoformat()
        bar = index.get(minute(d, '09:30'))
        if not bar:
            problems.append(f'{d}: NIFTY 09:30 candle unavailable; day skipped')
            continue
        spot = bar[0]
        vix_bar = vix.get(minute(d, '09:30'))
        prev_days = [x for x in sorted(daily) if x < day]
        prev = daily[prev_days[-1]] if prev_days else None
        day_open = daily.get(day, (None,))[0]
        expiries = expiry_map(day, weeklies, monthlies)
        report.append(f'## {d}  spot {spot}  expiries ' + ', '.join(f'{c} {e}' for c, e in expiries.items()))
        if 'fixed' in strategies:
            if not prev or day_open is None:
                problems.append(f'{d}: daily NIFTY history incomplete; Fixed Entry skipped')
            else:
                for choice, expiry in expiries.items():
                    strike = atm_100(spot)
                    ce = data.minutes(symbols.get(expiry, strike, 'CE'), first, last, option=True)
                    pe = data.minutes(symbols.get(expiry, strike, 'PE'), first, last, option=True)
                    result, why = fixed_session(day, choice, expiry, spot, vix_bar[0] if vix_bar else '',
                                                prev, day_open, ce, pe, symbols, now)
                    if result:
                        fixed_results.append(result)
                        s = result[0]
                        report.append(f'- Fixed {choice} {s["Strike"]} exp {s["Expiry"]}: entry CE {s["CE Entry Price"]} / PE {s["PE Entry Price"]}; '
                                      + ', '.join(f'{p}% {s[f"{p}% Profit"]}' for p in (10, 20, 30, 40, 50)))
                    else:
                        problems.append(f'{d} Fixed {why}')
        if 'strangle' in strategies:
            scenarios, issues = strangle_session(day, spot, expiries, symbols,
                                                 lambda sym: data.minutes(sym, first, last, option=True))
            problems += [f'{d} Strangle {x}' for x in issues]
            done = [s for s in scenarios if s.status == 'COMPLETED']
            report.append(f'- Strangle: {len(done)}/{len(scenarios)} scenarios completed from candles')
            for row in strangle.summary_rows(scenarios):
                report.append(f'  - {row[1]}% {row[2]} {row[4]}: ' + ', '.join(f'{p}% {row[5 + i]}' for i, p in enumerate(LEVELS) if p in (10, 20, 30, 40, 50)))
            strangle_all += scenarios

    report += ['', '## Data', *[f'- {x}' for x in data.log], f'- expired-data requests used: {data.expired_used}/{data.expired_budget}',
               '', '## Problems (left unfilled)', *([f'- {x}' for x in problems] or ['- none'])]

    if a.mode == 'write':
        import gspread
        from google.oauth2.service_account import Credentials
        client = gspread.authorize(Credentials.from_service_account_info(
            json.loads(os.environ['GOOGLE_SERVICE_ACCOUNT_JSON']), scopes=['https://www.googleapis.com/auth/spreadsheets']))
        book = client.open_by_key(BOOK)
        if fixed_results:
            u, ap, logs = write_fixed(book, fixed_results)
            report.append(f'\nWROTE Fixed: {u} summary rows updated, {ap} appended, {logs} log rows appended')
        complete_days = {}
        for sc in strangle_all:
            complete_days.setdefault(sc.day, []).append(sc)
        writable = [sc for day_scs in complete_days.values() for sc in day_scs]
        if writable:
            n_logs, n_sum = write_strangle(book, writable)
            report.append(f'WROTE Strangle: {n_logs} log rows, {n_sum} summary rows')
    else:
        report.append('\nPREVIEW ONLY: nothing written to Google Sheets.')

    text = '# Backfill ' + a.mode + '\n\n' + '\n'.join(report) + '\n'
    (OUT / 'report.md').write_text(text, encoding='utf-8')
    print(text)
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(text)


if __name__ == '__main__':
    main()
