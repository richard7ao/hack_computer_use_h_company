# Reliability soak

2026-11-28 15:54 UTC. 1/1 full unattended runs succeeded (bill -> claim approve -> file -> watch -> Denied -> approve -> file -> follow-up -> Overturned), no human intervention.

| Run | Result | To approval | Agent time | Total | Criteria met | Confirmation | Auto-retries |
|---|---|---|---|---|---|---|---|
| 1 | pass | 433 s | 573 s | 632 s | 2 | APL-771454 | none |

## Earlier: appeal-only soak (2026-11-28 14:23 UTC)

Fight -> approve -> file -> follow-up -> Overturned, unattended.

| Run | Result | To approval | Agent time | Total | Criteria met | Confirmation | Auto-retries |
|---|---|---|---|---|---|---|---|
| 1 | pass | 135 s | 305 s | 354 s | 2 | APL-592266 | none |
| 2 | pass | 135 s | 258 s | 323 s | 2 | APL-623147 | none |
| 3 | **fail** | | | | | | Connection refused (operator restarted the server mid-run; not an app failure) |

Earlier unattended passes the same day: 1/1 (pilot with parallel rules agent), 1/1 (inbox start). Total across the day: 5/5 runs not interrupted by the operator (4 appeal-only, 1 full flow).
