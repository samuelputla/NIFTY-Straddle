import unittest
from exit_time_comparison import deadline,replay_leg,window_clocks,normalize_bars,compare,History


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
        with self.assertRaisesRegex(ValueError,'Conflicting OHLC at duplicate timestamp 09:30'):replay_leg(leg,clean,'15:30')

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


if __name__=='__main__':unittest.main()



