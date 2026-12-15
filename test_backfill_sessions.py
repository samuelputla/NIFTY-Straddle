import unittest
from datetime import date, datetime, timedelta

import backfill_sessions as b
from paper_option_charges import total_charges

DAY = date(2026, 12, 9)


def bars(entry, high_at=None, high=None, exit_open=None, drop=()):
    out = {}
    start = b.minute(DAY.isoformat(), '09:30')
    for i in range(331):
        t = start + timedelta(minutes=i)
        if t.strftime('%H:%M') in drop:
            continue
        h = high if high_at and t.strftime('%H:%M') == high_at else entry + 1
        o = exit_open if (exit_open is not None and t.strftime('%H:%M') == '15:00') else entry
        out[t] = (o, h, entry - 1, entry, 100, 6500)
    return out


class Rules(unittest.TestCase):
    def test_atm_rounds_half_up_to_100(self):
        self.assertEqual(b.atm_100(25050), 25100)
        self.assertEqual(b.atm_100(25049.95), 25000)

    def test_symbols(self):
        self.assertEqual(b.built_symbol(date(2026, 12, 15), 25000, 'CE', False), 'NSE:NIFTY26D1525000CE')
        self.assertEqual(b.built_symbol(date(2026, 12, 29), 25000, 'PE', True), 'NSE:NIFTY26DEC25000PE')

    def test_expiries(self):
        weeklies = b.weekly_expiries(date(2026, 12, 1), date(2027, 1, 20))
        self.assertIn(date(2026, 12, 15), weeklies)
        monthly = {e for e in weeklies if (e + timedelta(days=7)).month != e.month}
        self.assertIn(date(2026, 12, 29), monthly)
        m = b.expiry_map(date(2026, 12, 15), weeklies, monthly)
        self.assertEqual((m['Current Week'], m['Next Week'], m['Monthly']),
                         (date(2026, 12, 15), date(2026, 12, 22), date(2026, 12, 29)))

    def test_leg_stop_and_time_exit(self):
        entry, path, exit_, n = b.session_bars(bars(100, '10:15', 111, 90), DAY.isoformat())
        self.assertEqual(n, 330)
        self.assertEqual(b.simulate_leg(100, path, exit_[0], 10), (110.0, '10:15:00', 'SL', True))
        self.assertEqual(b.simulate_leg(100, path, exit_[0], 15), (90, '15:00:00', '15:00 EXIT', False))

    def test_fixed_session_profit_matches_collector_formula(self):
        sym = b.Symbols({}, {date(2026, 12, 29)})
        (s, logs), why = b.fixed_session(DAY, 'Current Week', date(2026, 12, 15), 25060.0, 11.5,
                                         (0, 25200.0, 24900.0, 25000.0), 25030.0,
                                         bars(100, '10:15', 111, 90), bars(80, exit_open=70), sym, 'now')
        self.assertIsNone(why)
        self.assertEqual(s['Strike'], 25100)
        expected = round(((100 - 110) + (80 - 70)) * 65 - total_charges(100, 110, 80, 70, 65), 2)
        self.assertEqual(s['10% Profit'], expected)
        self.assertEqual(s['10% CE SL'], 'HIT @ 110.00; candle 10:15:00')
        self.assertEqual(len(logs), 9)
        self.assertEqual(logs[0]['Run Type'], b.RUN_TYPE)
        self.assertEqual(s['Run Status'], 'COMPLETED')
        self.assertIn('backfill', s['Entry Data Status'])

    def test_fixed_session_rejects_missing_entry(self):
        sym = b.Symbols({}, set())
        result, why = b.fixed_session(DAY, 'Current Week', date(2026, 12, 15), 25060.0, 11.5,
                                      (0, 1, 1, 1.0), 1.0, bars(100, drop=('09:30',)), bars(80), sym, 'now')
        self.assertIsNone(result)
        self.assertIn('incomplete', why)

    def test_strangle_engine_over_candles(self):
        sym = b.Symbols({}, {date(2026, 12, 29)})
        exp = {'Current Week': date(2026, 12, 15), 'Next Week': date(2026, 12, 22), 'Monthly': date(2026, 12, 29)}
        scenarios, problems = b.strangle_session(DAY, 25060.0, exp, sym, lambda s: bars(50, '11:00', 80, 40))
        self.assertEqual(len(scenarios), 81)
        self.assertFalse(problems)
        self.assertTrue(all(sc.status == 'COMPLETED' for sc in scenarios))
        sc = next(x for x in scenarios if x.pct == 50)
        self.assertEqual(sc.exits['CE'][0], 75.0)

    def test_strangle_missing_contract_left_incomplete(self):
        sym = b.Symbols({}, {date(2026, 12, 29)})
        exp = {'Current Week': date(2026, 12, 15), 'Next Week': date(2026, 12, 22), 'Monthly': date(2026, 12, 29)}
        scenarios, problems = b.strangle_session(DAY, 25060.0, exp, sym,
                                                 lambda s: {} if 'D15' in s else bars(50))
        cw = [x for x in scenarios if x.choice == 'Current Week']
        self.assertTrue(all(x.status != 'COMPLETED' and not x.entries for x in cw))
        self.assertTrue(problems)


if __name__ == '__main__':
    unittest.main()


class FakeWS:
    def __init__(self, values):
        self.values, self.updates, self.appends = values, [], []
    def get_all_values(self):
        return self.values
    def batch_update(self, updates, value_input_option):
        self.updates += updates
    def append_rows(self, rows, value_input_option):
        self.appends += rows


class WriteStrangle(unittest.TestCase):
    def test_summary_written_per_day(self):
        sym = b.Symbols({}, {date(2026, 12, 29)})
        all_sc = []
        for day in (date(2026, 12, 9), date(2026, 12, 10)):
            global DAY
            DAY = day
            exp = {'Current Week': date(2026, 12, 15), 'Next Week': date(2026, 12, 22), 'Monthly': date(2026, 12, 29)}
            all_sc += b.strangle_session(day, 25060.0, exp, sym, lambda s: bars(50))[0]
        DAY = date(2026, 12, 9)
        summary = FakeWS([b.strangle.SUMMARY_HEADERS] + [[d, str(x), c, '', 'INCOMPLETE'] for d in ('2026-12-09', '2026-12-10')
                                                         for x in b.strangle.DISTANCES for c in b.CHOICES])
        logs = FakeWS([b.strangle.HEADERS])
        book = type('Book', (), {'worksheet': lambda self, name: summary if name == b.strangle.SUMMARY else logs})()
        n_logs, n_sum = b.write_strangle(book, all_sc)
        self.assertEqual((n_logs, n_sum), (162, 18))
        self.assertEqual({u['values'][0][0] for u in summary.updates}, {'2026-12-09', '2026-12-10'})
