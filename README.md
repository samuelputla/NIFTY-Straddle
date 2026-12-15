# NIFTY Paper Research

This repository collects forward paper estimates only. No real trading is enabled.

**Daily:** renew the FYERS token each trading day before 09:00 IST: see [FYERS daily login](FYERS_DAILY_LOGIN.md).

- Fixed Entry Straddles: nearest-100 ATM short straddle at 09:30 across Current Week, Next Week and Monthly expiries, each with nine independent stop levels and a 15:00 exit. See [Monthly](MONTHLY_EXPIRY.md) and [Next Week](NEXT_EXPIRY_STRADDLE.md).
- [Short Strangle Paper Research](short_strangle/README.md): independent project module and workflow; frozen 09:30 spot, 1%/1.5%/2% distances, nearest-100 strikes, three expiries, nine independent stops, 15:00 exit and no re-entry. Two dedicated tabs in the existing workbook.

Paper threshold stop fills are assumptions. Missing data is not zero profit; unhedged shorts have no guaranteed loss cap. See each project's documentation for evidence, costs, coverage and automation constraints.

## Daily strike rounding

From 9 December 2026, all three daily Fixed Entry runners (Current Week, Next Week and Monthly) select the nearest 100-point ATM strike; exact halfway values round upward (25,050 → 25,100). Short Strangle continues to calculate each CE/PE percentage-distance target from the captured spot, then rounds each target independently to the nearest 100 with halfway values upward. Existing recorded sessions retain their original strikes.
