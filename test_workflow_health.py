import unittest
from datetime import datetime
from workflow_health import evaluate,IST
DAY='2026-11-06'
W='short-strangle.yml'
def at(clock,day=DAY):return datetime.fromisoformat(day+'T'+clock+'+05:30')
def run(status='completed',conclusion='success',event='schedule',day=DAY,id=1):return {'id':id,'status':status,'conclusion':conclusion,'event':event,'created_at':day+'T03:40:00Z','html_url':'https://github.com/fixture/run/'+str(id)}
class HealthTests(unittest.TestCase):
 def test_not_due_before_grace(self):self.assertEqual(evaluate(W,[],at('09:15:00'))['status'],'NOT DUE')
 def test_missing_after_grace(self):self.assertEqual(evaluate(W,[],at('09:20:00'))['status'],'MISSING')
 def test_push_runs_not_counted_as_collection(self):self.assertEqual(evaluate(W,[run(event='push')],at('15:20:00'))['status'],'MISSING')
 def test_success_failure_queued_and_stalled(self):
  for r,state in [(run(),'SUCCESS'),(run(conclusion='failure'),'FAILED'),(run('queued',None),'QUEUED'),(run('in_progress',None),'STALLED')]:self.assertEqual(evaluate(W,[r],at('15:20:00'))['status'],state)
 def test_live_strangle_not_failed_before_finish(self):self.assertEqual(evaluate(W,[run('in_progress',None)],at('09:20:00'))['status'],'RUNNING')
 def test_old_success_does_not_cover_today(self):self.assertEqual(evaluate(W,[run(day='2026-11-05')],at('15:20:00'))['status'],'MISSING')
 def test_mixed_runs_require_review(self):self.assertEqual(evaluate(W,[run(conclusion='failure'),run(id=2)],at('15:20:00'))['status'],'REVIEW')
 def test_calendar_and_unknown_year(self):
  self.assertEqual(evaluate(W,[],at('17:20:00','2026-11-08'))['status'],'NO SESSION')
  self.assertEqual(evaluate(W,[],at('17:20:00','2027-01-26'))['status'],'REVIEW')
if __name__=='__main__':unittest.main()
