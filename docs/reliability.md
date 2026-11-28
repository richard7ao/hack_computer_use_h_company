# Reliability soak

2026-11-28 14:23 UTC. 2/2 completed unattended runs succeeded (run 3 was aborted by an operator server restart mid-run, connection refused — not an app failure) (Fight -> approve -> file -> follow-up -> Overturned), no human intervention.

| Run | Result | To approval | Agent time | Total | Criteria met | Confirmation | Auto-retries |
|---|---|---|---|---|---|---|---|
| 1 | pass | 135 s | 305 s | 354 s | 2 | APL-592266 | none |
| 2 | pass | 135 s | 258 s | 323 s | 2 | APL-623147 | none |
| 3 | **fail** | | | | | | <urlopen error [Errno 61] Connection refused> |

Earlier unattended passes the same day: 1/1 (pilot with parallel rules agent), 1/1 (inbox start). Total: 4/4 runs that were not interrupted by the operator.
