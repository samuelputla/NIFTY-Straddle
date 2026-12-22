import unittest
from exit_time_comparison import deadline,replay_leg,window_clocks,normalize_bars,compare,History,HEADERS,LEGACY_HEADERS


def bars(end):
    return {c:[i*60,80,90,70,80,1] for i,c in enumerate(window_clocks(end)+[end])}


class ComparisonTests(unittest.TestCase):
    def test_raw_and_prefixed_access_tokens(self):
        from pathlib import Path
        self.assertEqual(History('example-token','2026-12-07',Path('.')).http.headers['Authorization'],
                         'M2DACFCYUO-100:example-token')
        self.assertEqual(History('custom:example-token','2026-12-07',Path('.')).http.headers['Authorization'],
                         'custom:example-token')

    def test_actual_expiry_date_selects_deadline(self):
        self.assertEqual(deadline('2026-12-08','08-12-2026'),'15:15')
        self.assertEqual(deadline('2026-12-08','2026-12-15'),'15:30')
        self.assertEqual(deadline('2026-12-07','2026-12-07'),'15:15')
        with self.assertRaises(ValueError):deadline('2026-12-08','2026-12-07')

    def test_stopped_leg_is_never_reopened(self):
        b=bars('15:30');leg={'entry':100,'stop':125,'stopped':True,'baseline_exit':127,'baseline_time':'10:00:00'}
        self.assertEqual(replay_leg(leg,b,'15:30')[:2],(127,'10:00:00'))

    def test_survivor_can_hit_stop_after_three(self):
        b=bars('15:30');b['15:05'][2]=126
        leg={'entry':100,'stop':125,'stopped':False}
        self.assertEqual(replay_leg(leg,b,'15:30')[:2],(125,'15:05:00'))

    def test_deadline_bar_high_cannot_trigger_stop_before_exit(self):
        b=bars('15:15');b['15:15']=[1,82,150,60,95,1]
        leg={'entry':100,'stop':125,'stopped':False}
        result=replay_leg(leg,b,'15:15')
        self.assertEqual(result[0],82)
        self.assertEqual(result[3:6],(90,70,345))

    def test_missing_candles_block_publication(self):
        b=bars('15:30');del b['15:29']
        with self.assertRaises(ValueError):replay_leg({'stopped':False,'stop':125},b,'15:30')

    def test_nonexpiry_window_has_360_minutes(self):
        self.assertEqual(len(window_clocks('15:30')),360)

    def test_strategy_comparisons_use_expiry_deadline_and_recompute_fees(self):
        leg={'entry':100,'stop':150,'stopped':False,'baseline_exit':90}
        def scenario(family,end):
            return {'id':family,'day':'2026-12-08','family':family,'choice':'Current Week',
                    'expiry':'2026-12-08' if end=='15:15' else '2026-12-15', 'sl':50,
                    'distance':'' if family=='Fixed Entry' else 1,'quantity':65,'deadline':end,
                    'baseline':1000,'CE':{**leg,'symbol':'CE'},'PE':{**leg,'symbol':'PE'}}
        full=bars('15:30'); full['15:15'][1]=85;full['15:30'][1]=75
        logs=compare([scenario('Fixed Entry','15:15'),scenario('Short Strangle','15:30')],lambda s:full)
        self.assertEqual(logs[0][16:18],[85,85]); self.assertEqual(logs[1][16:18],[75,75])
        self.assertEqual([r[7] for r in logs],['15:15:00','15:30:00'])
        self.assertNotEqual(logs[0][22],logs[1][22])

    def test_conflicting_price_duplicates_rejected(self):
        from datetime import datetime
        from exit_time_comparison import IST
        at=int(datetime(2026,12,7,9,30,tzinfo=IST).timestamp())
        clean=normalize_bars([[at,80,90,70,85,1],[at,80,91,70,85,1]],'2026-12-07')
        self.assertNotIn('09:30',clean); self.assertEqual(set(clean.conflicts),{'09:30'})
        leg={'stopped':False,'stop':500,'baseline_exit':80,'baseline_time':'15:00:00'}
        self.assertEqual(clean.ranges['09:30'],(91,70))

    def test_duplicates_before_three_use_widest_range(self):
        from datetime import datetime,timedelta
        from exit_time_comparison import IST
        start=datetime(2026,12,15,9,30,tzinfo=IST)
        rows=[[int((start+timedelta(minutes=i)).timestamp()),80,90,70,85,1] for i in range(361)]
        dup=int(datetime(2026,12,15,11,14,tzinfo=IST).timestamp())
        rows+=[[dup,81,99,60,85,1]]
        b=normalize_bars(rows,'2026-12-15')
        result=replay_leg({'stopped':False,'stop':500},b,'15:30')
        self.assertEqual(result[0],80); self.assertEqual(result[3:5],(99,60))

    def test_duplicates_from_three_still_block(self):
        from datetime import datetime,timedelta
        from exit_time_comparison import IST
        start=datetime(2026,12,15,9,30,tzinfo=IST)
        rows=[[int((start+timedelta(minutes=i)).timestamp()),80,90,70,85,1] for i in range(361)]
        rows+=[[int(datetime(2026,12,15,15,5,tzinfo=IST).timestamp()),81,99,60,85,1]]
        with self.assertRaisesRegex(ValueError,'15:05'):replay_leg({'stopped':False,'stop':500},normalize_bars(rows,'2026-12-15'),'15:30')

    def test_conflicting_duplicate_outside_window_ignored(self):
        from datetime import datetime,timedelta
        from exit_time_comparison import IST
        start=datetime(2026,12,7,9,30,tzinfo=IST)
        rows=[[int((start+timedelta(minutes=i)).timestamp()),80,90,70,85,1] for i in range(0,122)]
        late=int(datetime(2026,12,7,15,29,tzinfo=IST).timestamp())
        rows=[[int((start+timedelta(minutes=i)).timestamp()),80,90,70,85,1] for i in range(361)]
        rows+= [[late,81,95,70,85,1]]
        bars=normalize_bars(rows,'2026-12-07')
        leg={'stopped':False,'stop':500,'baseline_exit':80,'baseline_time':'15:00:00'}
        self.assertEqual(replay_leg(leg,bars,'15:15')[0],80)
        with self.assertRaises(ValueError):replay_leg(leg,bars,'15:30')



class ThreeExitTests(unittest.TestCase):
    def scenario(self, expiry):
        leg={'entry':100,'stop':150,'stopped':False,'baseline_exit':90}
        return {'id':'x','day':'2026-12-08','family':'Fixed Entry','choice':'Current Week','expiry':expiry,'sl':50,
                'distance':'','quantity':65,'deadline':deadline('2026-12-08',expiry),'baseline':1000,
                'CE':{**leg,'symbol':'CE'},'PE':{**leg,'symbol':'PE'}}

    def test_headers_keep_dashboard_columns_and_add_both_exits(self):
        self.assertEqual(HEADERS[:len(LEGACY_HEADERS)], LEGACY_HEADERS)
        self.assertEqual(len(HEADERS), len(LEGACY_HEADERS)+18)
        self.assertIn('15:15 Net P&L', HEADERS); self.assertIn('15:30 Net P&L', HEADERS)

    def test_non_expiry_row_has_1515_and_1530_exits(self):
        b=bars('15:30'); b['15:15'][1]=85; b['15:30'][1]=75
        row=dict(zip(HEADERS, compare([self.scenario('2026-12-15')], lambda s:b)[0]))
        self.assertEqual((row['15:15 CE Exit'],row['15:30 CE Exit']),(85,75))
        self.assertEqual(row['15:30 Net P&L'], row['Parallel Net P&L'])
        self.assertEqual(row['15:15 Change Net P&L'], round(row['15:15 Net P&L']-1000,2))

    def test_expiry_day_1530_uses_last_minute_close(self):
        b=bars('15:15')
        for c in window_clocks('15:30'):
            b.setdefault(c,[0,80,90,70,80,1])
        b['15:29']=[0,79,90,70,77,1]
        row=dict(zip(HEADERS, compare([self.scenario('2026-12-08')], lambda s:b)[0]))
        self.assertEqual(row['15:30 CE Exit'], 77)
        self.assertIn('15:29 minute close', row['15:30 CE Reason'])
        self.assertEqual(row['15:15 Net P&L'], row['Parallel Net P&L'])

    def test_expiry_day_missing_1529_blocks(self):
        b=bars('15:15')
        with self.assertRaises(ValueError):
            replay_leg({'stopped':False,'stop':150},b,'15:30',expiry_day=True)

    def test_restored_candles_only_for_same_session(self):
        import json, tempfile
        from datetime import datetime
        from pathlib import Path
        from exit_time_comparison import IST
        with tempfile.TemporaryDirectory() as d:
            at=int(datetime(2026,12,8,9,30,tzinfo=IST).timestamp())
            (Path(d)/'a').mkdir(); (Path(d)/'b').mkdir()
            (Path(d)/'a'/'history-NSE_X.json').write_text(json.dumps({'s':'ok','candles':[[at-86400,1,1,1,1,1]]}))
            (Path(d)/'b'/'history-NSE_X.json').write_text(json.dumps({'s':'ok','candles':[[at,1,1,1,1,1]]}))
            h=History('t','2026-12-08',Path(d),restored=d)
            self.assertEqual(h.restored_body('NSE:X')['candles'][0][0], at)
            self.assertIsNone(History('t','2026-12-09',Path(d),restored=d).restored_body('NSE:X'))

    def test_no_expired_requests_without_budget(self):
        from pathlib import Path
        self.assertIsNone(History('t','2026-12-08',Path('.')).expired_body('NSE:X'))


if __name__=='__main__':unittest.main()
