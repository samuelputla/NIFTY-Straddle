"""Regression checks for quote timestamps and fixed-entry exit times."""
import ast,unittest
from pathlib import Path
from datetime import datetime
from quote_quality import IST,trade_timestamp

ROOT=Path(__file__).parent

class QualityTests(unittest.TestCase):
 def test_trade_timestamp(self):
  for value in [None,'',0,'bad',1793232000,1793232000000,float('nan')]:self.assertIsNone(trade_timestamp(value))
  stamp=datetime(2026,10,29,9,30,tzinfo=IST)
  self.assertEqual(trade_timestamp(stamp.timestamp()),stamp)
 def test_fixed_exits_use_event_time(self):
  for path in ['today_test.py','next_expiry_straddle.py','monthly_expiry_straddle.py']:
   tree=ast.parse((ROOT/path).read_text(encoding='utf-8'))
   for n in ast.walk(tree):
    if isinstance(n,ast.Assign) and any(isinstance(t,ast.Subscript) and isinstance(t.value,ast.Name) and t.value.id=='scenario' and isinstance(t.slice,ast.Constant) and t.slice.value in ['ce_exit_time','pe_exit_time'] for t in n.targets):
     # handle_sl has event time now_ist(); end-of-day has actual finalization receipt.
     self.assertNotIn('final_ce_time',ast.unparse(n.value));self.assertNotIn('final_pe_time',ast.unparse(n.value))
if __name__=='__main__':unittest.main()

