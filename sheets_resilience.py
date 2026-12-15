"""Bounded retries for reads and deterministic Sheet writes; no append retries."""
import random,time
from gspread.http_client import HTTPClient
from gspread.exceptions import APIError

class ResilientHTTPClient(HTTPClient):
 def request(self,method,endpoint,**kwargs):
  safe=method.lower()=='get' or (method.lower()=='post' and endpoint.endswith('/values:batchUpdate'))
  for attempt in range(7):
   try:return super().request(method,endpoint,**kwargs)
   except APIError as error:
    if not safe or error.response.status_code not in (429,500,502,503,504) or attempt==6:raise
    time.sleep(min(32,2**attempt)+random.random())
