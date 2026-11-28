# Pitch: live run on stage (about 3 minutes)

Two halves: the 60 s video tells the story (Claude-made, animated + replay of a real run), then **Richard takes over
with a live demo** so the judges see it is not just an animation. The trick: start the live run *before* the video,
so it reaches the approval step while the video plays, and Richard picks it up live at 1:05.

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
| -1:00 | While being introduced / setting up: click **Fight this denial**. Measured: it reaches the approval step **118 s** later (rehearsal, 28 Nov). | — |
| 0:00 | Start. | "Before I begin: a minute ago I kicked off a live agent on this laptop. Remember that." |
| 0:05 | Play the 60 s video. | (The video speaks.) |
| 1:05 | **Take over.** Switch to the dashboard. It should be at "Your appeal is ready for review" (measured 118 s from Fight to approval). | "That video was the story. This is live. While you watched, an H agent opened my inbox, found the denial email, followed it into the portal, read the denial, opened Aetna's actual policy on aetna.com, and matched the records." Click "Watch the agent live" on a step to show H's own replay. |
| 1:20 | Point at the review grid and a citation chip. | "Every claim in this letter is tied to the policy and the record. Nothing it can't support." |
| 1:30 | Click **Approve and file**. | "And nothing is filed until I say so. That's enforced in code: only this step gets a one-time filing code." |
| 1:35-3:00 | While it files (about 95 s): | "It's typing the appeal into the insurer's portal right now. Then we check the portal stored exactly the letter I approved." Mention: H Agents API, one typed session per step, 21 tests, adversarial review. |
| ~3:00 | Click **Reviewer decides (demo)**, then **Check status again**. | "The insurer's decision is simulated, but the follow-up is real: the agent goes back and reads the result." |
| end | Point at "Overturned - claim approved" and the time. | "Three and a half minutes of agent work. One click from me. Almost nobody appeals. In Medicare, four in five who do, win. Overturn does it for them." |

## Hit every judging criterion (say these out loud)

| Weight | Criterion | Line to say | Proof on screen |
|---|---|---|---|
| 25% | Real computer use | "No APIs. Insurer portals don't have them. Two H agents read Aetna's real website in parallel while a third works the portal." | "Watch the agent live" links; aetna.com CPB 0236 in the replay |
| 25% | Reliability | "We ran it unattended, back to back: see docs/reliability.md. Read-only steps retry themselves; filing never retries and can't double-file." | `docs/reliability.md` pass rate; 22 tests |
| 20% | Impact | "Under 1% appeal. In Medicare, four in five who do, win. The gap is legwork, and legwork is what computer use is for." | stat cards |
| 15% | Originality | "Filing is gated in the portal by a one-time code issued only after approval, and we check the portal stored exactly the letter you approved. Every sentence in the letter is cited to the insurer's own policy." | citation chips; review grid |
| 10% | UX and control | "You see every step live, edit the letter, and nothing is filed until you click Approve." | approve gate |
| 5% | Demo | Video then live run. | — |

## Bonus if there's time (30 s)

Scroll to **Send a new claim**, click **Prepare claim**, then **Approve and send claim**. The agent submits a new claim in the portal behind the same one-time-code gate (live-tested: CLM-37077).

## If something breaks

- Steps 1-3 still running at 1:05: talk over the live view ("Watch the agent live" link), then continue.
- Anything fails: switch to the backup tab `?mock=overturned` and say "here's the same flow from our last live run".
- Tunnel dies: the dashboard refuses to start a run and says so. Use the backup tab.

## Q&A answers

- **Where's 81% from?** KFF: 80.7% of appealed Medicare Advantage prior-authorization denials were overturned in 2024. For ACA marketplace plans it's 44% (2023). Both beat not appealing.
- **Is the policy real?** Yes, Aetna CPB 0236, read live from aetna.com. The portal, patient and decision are simulated.
- **Why computer use and not an API?** Insurer portals have no API. The appeal is portal legwork.
- **What stops it filing something wrong?** One-time filing code after approval; the stored letter is checked against the approved one; criteria only from the insurer's own site.
- **Existing tools?** Counterforce, Claimable, Fight Health Insurance draft letters from an upload. Overturn does the legwork around the letter: get the documents, find the criteria, file, follow up.
