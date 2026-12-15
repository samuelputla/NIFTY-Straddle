"""Fail fast when today's FYERS access token is missing or expired.

FYERS tokens expire daily at 06:30 IST and must be renewed by a manual 2FA login
(run `python get_token.py` on your PC). Collectors call this first so an expired
token shows up as a clear failure instead of a silent empty session.
Read-only: calls the FYERS profile endpoint only. Never prints the token.
"""
import os
import sys
import time

import requests

CLIENT_ID = os.getenv("FYERS_CLIENT_ID", "M2DACFCYUO-100").strip()
URL = "https://api-t1.fyers.in/api/v3/profile"
EXPIRED_CODES = {-8, -15, -16, -17}
FIX = "Renew it: run `python get_token.py` on your PC (FYERS login + 2FA), then re-run this workflow."


def check(token, get=requests.get, sleep=time.sleep):
    if not token:
        return False, "FYERS_ACCESS_TOKEN secret is empty. " + FIX
    last = "no response"
    for attempt in range(3):
        try:
            response = get(URL, headers={"Authorization": f"{CLIENT_ID}:{token}"}, timeout=(5, 15))
            body = response.json() if response.content else {}
        except (requests.RequestException, ValueError) as error:
            last = type(error).__name__
            sleep(3 * (attempt + 1))
            continue
        if body.get("s") == "ok":
            return True, "FYERS token valid"
        code = body.get("code")
        try:
            code = int(code)
        except (TypeError, ValueError):
            pass
        if response.status_code == 401 or code in EXPIRED_CODES:
            return False, f"FYERS token expired or invalid (code {code}). " + FIX
        last = f"HTTP {response.status_code}, code {code}"
        if response.status_code in (429, 500, 502, 503, 504):
            sleep(3 * (attempt + 1))
            continue
        break
    return False, f"FYERS token could not be verified ({last}). " + FIX


def main():
    ok, message = check(os.getenv("FYERS_ACCESS_TOKEN", "").strip())
    print(message)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(("### FYERS token OK\n" if ok else "### FYERS token problem\n") + message + "\n")
    if not ok:
        print("::error title=FYERS token::" + message)
        sys.exit(1)


if __name__ == "__main__":
    main()
