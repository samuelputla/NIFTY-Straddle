"""Daily FYERS login: generate today's access token and update the GitHub secret.

SEBI's retail algo framework (effective 1 April 2026) requires a manual 2FA login
every trading day; FYERS has disabled refresh tokens. Run this each trading day
after 06:30 IST and before about 09:00 IST, from the repository folder:

    python get_token.py

You log in to FYERS yourself in the browser (including 2FA). The script then
checks the token works and stores it in the FYERS_ACCESS_TOKEN repository secret
using the GitHub CLI (`gh`), so the morning collectors can use it. The token is
never printed. Nothing here places orders.

Options:
    --no-github   only verify the token; do not update the GitHub secret
    --save-local  also write the token to access_token.txt (git-ignored)

The FYERS app secret is read from the FYERS_SECRET_KEY environment variable if
set, otherwise you are asked for it (input hidden).
"""
import argparse
import getpass
import os
import shutil
import subprocess
import sys
import webbrowser
from datetime import datetime, time
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from fyers_apiv3 import fyersModel

CLIENT_ID = os.getenv("FYERS_CLIENT_ID", "M2DACFCYUO-100").strip()
REDIRECT_URI = os.getenv("FYERS_REDIRECT_URI", "https://fyers.in").strip()
REPO = "samuelputla/NIFTY-Straddle"
SECRET_NAME = "FYERS_ACCESS_TOKEN"
IST = ZoneInfo("Asia/Kolkata")


def auth_code_from(text):
    """Accept either the bare auth_code or the whole redirected URL."""
    text = text.strip()
    if "auth_code=" in text:
        values = parse_qs(urlparse(text).query).get("auth_code")
        if values:
            return values[0]
    return text


def verify(token):
    fyers = fyersModel.FyersModel(client_id=CLIENT_ID, is_async=False, token=token, log_path="")
    profile = fyers.get_profile()
    if profile.get("s") != "ok":
        raise SystemExit(f"Token check failed: code {profile.get('code')}, {profile.get('message')}")
    data = profile.get("data") or {}
    return data.get("name") or data.get("fy_id") or "account"


def update_github_secret(token):
    if not shutil.which("gh"):
        raise SystemExit(
            "GitHub CLI (gh) not found. Install it with:  winget install --id GitHub.cli\n"
            "then run:  gh auth login   and run this script again.")
    result = subprocess.run(
        ["gh", "secret", "set", SECRET_NAME, "--repo", REPO],
        input=token, text=True, capture_output=True)
    if result.returncode != 0:
        raise SystemExit("Could not update the GitHub secret: " + (result.stderr.strip() or "unknown error")
                         + "\nCheck `gh auth status` and that your account can manage this repository's secrets.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--no-github", action="store_true", help="verify only; do not update the GitHub secret")
    parser.add_argument("--save-local", action="store_true", help="also save the token to access_token.txt")
    args = parser.parse_args()

    now = datetime.now(IST)
    if now.time() < time(6, 30):
        print(f"Warning: it is {now:%H:%M} IST. FYERS tokens expire daily at 06:30 IST, "
              "so a token made now will stop working at 06:30. Run again after 06:30.\n")

    secret = os.getenv("FYERS_SECRET_KEY", "").strip() or getpass.getpass("Enter FYERS app Secret ID (hidden): ").strip()
    if not secret:
        raise SystemExit("No FYERS app secret given.")

    session = fyersModel.SessionModel(
        client_id=CLIENT_ID,
        secret_key=secret,
        redirect_uri=REDIRECT_URI,
        response_type="code",
        grant_type="authorization_code",
    )
    login_url = session.generate_authcode()

    print("=" * 60)
    print("FYERS LOGIN  -  log in and complete 2FA in the browser")
    print("=" * 60)
    print("If the browser does not open, copy this link:\n" + login_url + "\n")
    webbrowser.open(login_url)
    print("After login FYERS redirects to a page whose address contains auth_code=...")
    pasted = input("Paste that whole address (or just the auth_code): ")
    code = auth_code_from(pasted)
    if not code:
        raise SystemExit("No auth_code given.")

    session.set_token(code)
    response = session.generate_token()
    if response.get("s") != "ok" or not response.get("access_token"):
        raise SystemExit(f"Token generation failed: code {response.get('code')}, {response.get('message')}")
    token = response["access_token"]

    who = verify(token)
    print(f"\nToken works for {who}.")

    if args.save_local:
        with open("access_token.txt", "w", encoding="utf-8") as f:
            f.write(token)
        print("Saved to access_token.txt (git-ignored).")

    if args.no_github:
        print("GitHub secret NOT updated (--no-github).")
    else:
        update_github_secret(token)
        print(f"GitHub secret {SECRET_NAME} updated for {REPO} at {datetime.now(IST):%H:%M} IST.")
    print("Done. Valid until 06:30 IST tomorrow.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nCancelled.")
