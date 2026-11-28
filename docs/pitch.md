# Pitch: live run on stage (about 3 minutes)

The move that wins the room: the agent runs **live while you talk**, and the demo ends on a result that happened in
front of the judges. The video carries the story; the live dashboard proves it is real.

## 10 minutes before the slot

1. Tunnel alive: open `PORTAL_URL` on your phone; the "Member Portal (simulation)" sign-in page loads.
   If not: restart `cloudflared tunnel --url http://127.0.0.1:8701`, put the new URL in `.env`, restart the dashboard.
2. Reset the portal so the claim is denied again:
   `curl -s -X POST "$PORTAL_URL/reviewer/reset" --data-urlencode "key=$REVIEWER_KEY"`
3. Restart the dashboard (fresh state): `uv run --env-file .env uvicorn agent.server:app --port 8702`.
4. Open two windows: the dashboard `http://127.0.0.1:8702` and `video/out/overturn_demo.mp4` full screen.
5. Backup tab: `http://127.0.0.1:8702/?mock=overturned` (replay of real run 3).

## On stage

| Time | You do | You say |
|---|---|---|
| 0:00 | Click **Fight this denial** on the dashboard. | "I've just asked an H agent to fight a real-world style insurance denial. It's working now. While it does, here's why this matters." |
| 0:05 | Play the 60 s video. | (The video speaks.) |
| 1:05 | Switch to the dashboard. It should be at "Your appeal is ready for review" (steps 1-3 take about 2 minutes). | "That ran while you watched. It signed into the portal, read the denial, opened Aetna's actual policy on aetna.com, and matched the records." |
| 1:20 | Point at the review grid and a citation chip. | "Every claim in this letter is tied to the policy and the record. Nothing it can't support." |
| 1:30 | Click **Approve and file**. | "And nothing is filed until I say so. That's enforced in code: only this step gets a one-time filing code." |
| 1:35-3:00 | While it files (about 95 s): | "It's typing the appeal into the insurer's portal right now. Then we check the portal stored exactly the letter I approved." Mention: H Agents API, one typed session per step, 21 tests, adversarial review. |
| ~3:00 | Click **Reviewer decides (demo)**, then **Check status again**. | "The insurer's decision is simulated, but the follow-up is real: the agent goes back and reads the result." |
| end | Point at "Overturned - claim approved" and the time. | "Three and a half minutes of agent work. One click from me. Almost nobody appeals. Almost half who do, win. Overturn does it for them." |

## If something breaks

- Steps 1-3 still running at 1:05: talk over the live view ("Watch the agent live" link), then continue.
- Anything fails: switch to the backup tab `?mock=overturned` and say "here's the same flow from our last live run".
- Tunnel dies: the dashboard refuses to start a run and says so. Use the backup tab.

## Q&A answers

- **Is the policy real?** Yes, Aetna CPB 0236, read live from aetna.com. The portal, patient and decision are simulated.
- **Why computer use and not an API?** Insurer portals have no API. The appeal is portal legwork.
- **What stops it filing something wrong?** One-time filing code after approval; the stored letter is checked against the approved one; criteria only from the insurer's own site.
- **Existing tools?** Counterforce, Claimable, Fight Health Insurance draft letters from an upload. Overturn does the legwork around the letter: get the documents, find the criteria, file, follow up.
