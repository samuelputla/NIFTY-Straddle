# FYERS daily login

SEBI's retail algo framework (in force from 1 April 2026) requires a manual 2FA login
every trading day. FYERS has disabled refresh tokens and access tokens expire at
06:30 IST. The collectors read the token from the `FYERS_ACCESS_TOKEN` GitHub secret,
so it must be renewed each trading day **after 06:30 and before about 09:00 IST**.

## One-time setup (Windows PowerShell)

```powershell
# 1. Tools (skip any you already have)
winget install --id Git.Git -e
winget install --id GitHub.cli -e
winget install --id Python.Python.3.12 -e
# close and reopen PowerShell after installing

# 2. Sign the GitHub CLI in to your account (choose GitHub.com, HTTPS, browser login)
gh auth login

# 3. Get the repository
cd $HOME\Documents
git clone https://github.com/samuelputla/NIFTY-Straddle.git
cd NIFTY-Straddle

# 4. Python packages
python -m pip install fyers-apiv3 requests tzdata
```

Optional: so you are not asked for the FYERS app secret each day, store it once as a
user environment variable (it stays on your PC only):

```powershell
[Environment]::SetEnvironmentVariable("FYERS_SECRET_KEY", "<your FYERS app secret>", "User")
# reopen PowerShell afterwards
```

## Every trading day (after 06:30, before ~09:00 IST)

```powershell
cd $HOME\Documents\NIFTY-Straddle
git pull
python get_token.py
```

1. The FYERS login page opens. Log in and complete 2FA.
2. FYERS redirects to a page whose address contains `auth_code=...`. Copy that whole
   address and paste it into PowerShell.
3. The script checks the token and updates the `FYERS_ACCESS_TOKEN` secret.
   You should see `GitHub secret FYERS_ACCESS_TOKEN updated`.

The morning workflows start each run with `fyers_token_check.py`. If the token was not
renewed, the run stops with "FYERS token expired or invalid" instead of recording an
empty session.

## Morning schedule

| Time (IST, weekdays) | What happens |
| --- | --- |
| before 09:00 | You run `python get_token.py` |
| 09:10 | One scheduled wake-up starts the Paper Session Fallback, which dispatches both the Fixed Entry straddle and Short Strangle collectors |
| by 09:27 | Both collectors running |
| 09:30 | Paper entries |
