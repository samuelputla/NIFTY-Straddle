# Paper workflow scheduling and fallback

GitHub cron is best effort, not an exact-time service. On 12 November the 08:55 IST Fixed and Rolling schedules were created around 17:00 IST. Manual morning runs supplied the actual observations. A successful skipped workflow is not evidence of a collected session.

## Independent cloud wake-up

The owner-authorized cloud scheduled task updates only `.automation/cloud-wakeup.json` on main with current IST `date` and timezone-aware `issued_at`, using the existing blob SHA. Never store credentials in this file. Its push starts `Paper Session Fallback` (`session-control.yml`). This request is accepted for 15 minutes only. A local Codex reminder is not an independent cloud scheduler.

The controller reads Actions and summary dates before dispatching due workflows. Active runs, current-day completed or failed runs, and existing option summary rows prevent blind restarts. Failed or partial collections require review. Morning collectors are never dispatched after their cutoff. The close check is distinguished from morning Strangle collection by its run title.

| Workflow | Native target IST | Fallback window IST |
| --- | --- | --- |
| Fixed Entry | 08:55 weekdays | 08:55 to before 09:25 |
| Short Strangle collect | 09:10 weekdays | 09:10 to before 09:25 |
| Short Strangle verify | 15:05 weekdays | 15:07 to before 18:00 |

Fallback GitHub crons are additional attempts, not an independent timing guarantee. The independent cloud task must be saved, connected to GitHub with write access, and tested separately. A dispatch acceptance is not a completed collection. Inspect `session-control-report.json`, target jobs and the Sheet. Future scheduling remains unverified until its first occurrence.

## Audit findings and data limits

Collectors are paper-only. No broker order endpoint is authorized. The option observer captures entry Greeks/depth and 09:30–15:00 highs, with actual timing and availability. Missing historical entry Greeks cannot be recreated from a current API quote. Historical margin has no as-of calculator; current verification amounts must not become historical entry margins.

Retired Automatic Session Control / Daily Historical Validation workflows are not installed. Old `automation_dispatch.py` / `workflow_health.py` (now Fixed Entry / Short Strangle only) are historical helpers, not proof of an active schedule. Calendar checks (`market_calendar.py`) cover the verified 7 October–31 December 2026 interval plus a provisional 1–25 January 2027 bridge (weekdays only; NSE's 2027 holiday circular was not yet published on 15 December 2026). They fail closed from 26 January 2027 until the official 2027 list is added.

