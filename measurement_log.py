"""Additive paper evidence only: no pricing changes or broker calls."""
import json,math,threading
from pathlib import Path
from datetime import datetime
EXEC_HEADERS=['Event ID','Date','Family','Expiry Choice','SL %','Cycle','Symbol','Trigger Time','Stop Threshold','Observed Crossing LTP','Assumed Paper Fill','Adverse Difference Points','Adverse Difference INR','Bid','Ask','Evidence']
def finite(x):return isinstance(x,(int,float)) and math.isfinite(x)
def execution_row(day,family,choice,pct,cycle,symbol,at,threshold,observed,fill,bid='',ask=''):
 return [f'{day}|{family}|{choice}|{pct}|{cycle}|{symbol}',day,family,choice,pct,cycle,symbol,at,threshold,observed,fill,round(observed-threshold,4),round((observed-threshold)*65,2),bid,ask,'Observed crossing LTP; not an executable fill; bid/ask unavailable' if bid=='' or ask=='' else 'Observed crossing LTP; bid/ask snapshot only']
class EvidenceWriter:
 def __init__(self,book):self.book=book;self.lock=threading.Lock()
 def sheet(self,title,headers):
  existing={w.title:w for w in self.book.worksheets()};ws=existing.get(title)
  if ws is None:
   # Concurrent collectors may create the same additive tab: re-read on conflict.
   try:ws=self.book.add_worksheet(title,rows=5000,cols=len(headers))
   except Exception:
    ws=self.book.worksheet(title)
  rows=ws.get_all_values()
  if not any(any(str(v).strip() for v in row) for row in rows):ws.update(range_name='A1',values=[headers],value_input_option='RAW');rows=[headers]
  if title=='Option Premium Highs' and len(rows[0])==33 and len(headers)==40 and rows[0]==headers[:33]:
   # Append-only schema upgrade: preserve all original high/SL column offsets.
   if ws.col_count<len(headers):ws.resize(cols=len(headers))
   ws.update(range_name='A1',values=[headers],value_input_option='RAW');rows[0]=headers
  if rows[0]!=headers:raise RuntimeError('Unexpected measurement schema: '+title)
  return ws,rows
 def save(self,title,headers,rows,update=False):
  # Retired sheet: collectors must never recreate or publish execution measurements.
  if title=='Execution Measurements':return
  if not rows:return
  with self.lock:
   ws,prior=self.sheet(title,headers);positions={r[0]:i for i,r in enumerate(prior[1:],2) if r and r[0]};updates=[];new=[]
   for row in rows:
    if row[0] in positions:
     if update:updates.append({'range':'A'+str(positions[row[0]]),'values':[row]})
    else:new.append(row)
   if new:ws.append_rows(new,value_input_option='RAW')
   if updates:ws.batch_update(updates,value_input_option='RAW')
