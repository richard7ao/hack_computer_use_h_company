# Overturn build plan (today, submissions close 16:00 GMT)

Design: [design.md](design.md). Demo video: [demo-screenplay.md](demo-screenplay.md).

Each step lists its check. A step is done only when its check has passed on the real thing.

| # | Time | Step | Check | State |
|---|---|---|---|---|
| 1 | 10:50 | Mock portal `portal/app.py`: login, claims, denial letter, appeal form + upload, appeals status, reviewer decide/reset. | `uv run pytest` 4/4 pass. | done |
| 2 | 11:30 | Public URL for the portal (tunnel from this laptop, or Vercel). **Needs Richard's yes.** | Open the public URL on a phone, sign in, see claim CLM-20481. | waiting |
| 3 | 11:30 | H API key in `.env` as `HAI_API_KEY`. **Richard creates it at platform.hcompany.ai.** | Quickstart session with `h/web-surfer-flash` returns `completed`. | waiting |
| 4 | 11:45 | `agent/steps.py` step 1 `read_denial()`: H session on the portal returns typed `DenialFacts` (claim id, service, CPT, reason code, deadline). | One real session returns `claim_id == "CLM-20481"`, `cpt == "72148"`, `reason_code == "MN-01"`. | todo |
| 5 | 12:15 | Step 5 `file_appeal(letter)`: H session fills the appeal form, ticks confirm, submits, returns `confirmation`. Refuses to run without an approval token from step 4 of the flow. | Real session returns `APL-` number; `/appeals` shows it. Calling without approval raises. | todo |
| 6 | 12:45 | Step 2 `find_criteria(facts)`: H session on the public web finds published lumbar MRI coverage criteria; returns criteria list + source URL. | URL opens and contains the criteria text. | todo |
| 7 | 13:15 | Step 3 `draft_letter(facts, criteria, record)`: template letter with evidence table (criterion, record evidence, met, source). Claude drafting only if Richard approves the API spend. | Unit test: every criterion appears in the letter with its evidence line. | todo |
| 8 | 13:30 | Step 6 `check_status(confirmation)`: H session reads `/appeals`, returns status. | Returns "Under review", then "Overturned - claim approved" after reviewer decide. | todo |
| 9 | 13:45 | Dashboard (`agent/server.py` + one HTML page): Fight button, step cards with live-view links, evidence table, letter editor, Approve button, status. | Full run clicked through in the browser. | todo |
| 10 | 14:30 | Two end-to-end runs; reset portal between runs. | Both end "Overturned". | todo |
| 11 | 14:45 | Record raw footage per [demo-screenplay.md](demo-screenplay.md); cut 60 s video. | Video plays, 55-62 s, VO audible, every shot readable at 720p. | todo |
| 12 | 15:20 | README (what, how to run, stats with sources), pitch notes, submit. | Submitted before 16:00. | todo |

## Fallbacks

- H session too slow for the live slot: play the 60 s video, then show the `agent_view_url` replays.
- Step 2 cannot reach a criteria page: use the URL from the last good run, cited in the letter.
- No tunnel/deploy approval: demo steps 1, 5, 6 cannot run (H browser cannot reach localhost). Only step 2 works.
