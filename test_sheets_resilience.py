import unittest,requests
from sheets_resilience import ResilientHTTPClient
from unittest.mock import patch
class Tests(unittest.TestCase):
 def test_retry_rules_over_http(self):
  import os
  base=os.environ.get('QUOTA_TEST_URL')
  if not base:self.skipTest('Set QUOTA_TEST_URL to Postman simulation')
  session=requests.Session();c=ResilientHTTPClient(None,session=session)
  with patch('sheets_resilience.time.sleep') as sleep:
   response=c.request('get',base+'/reads');self.assertEqual(response.status_code,200);self.assertEqual(sleep.call_count,2)
   response=c.request('post',base+'/values:batchUpdate',json={'data':[{'range':'A2','values':[['event']]}]});self.assertEqual(response.status_code,200)
   from gspread.exceptions import APIError
   with self.assertRaises(APIError):c.request('post',base+'/values:append',json={})
  state=session.get(base+'/fixture/state').json()
  self.assertEqual(state['reads'],3);self.assertEqual(state['writes'],2);self.assertEqual(state['appends'],1)
if __name__=='__main__':unittest.main()

