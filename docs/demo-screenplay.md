# Overturn: 60-second demo video

Goal: a judge who sees only this video understands the frustration, sees the H agent do real computer use,
sees the customer stay in control, and remembers one number.

Format: 1920x1080, 30 fps, 60 s (hard limit 62 s). Voice-over (VO) recorded separately, captions burned in.
Speed up agent footage (4-8x) and say so on screen ("4x"); never fake a step.

## Shot list

| Time | Picture | VO (spoken) | On-screen text |
|---|---|---|---|
| 0:00-0:05 | Portal claim page, slow push-in on the red **DENIED** and "MN-01 Not medically necessary". | "Jordan's MRI was just denied." | `Claim CLM-20481: DENIED` |
| 0:05-0:12 | Black card, three numbers appear one by one. | "1 in 5 claims get denied. Fewer than 1% are appealed. And almost half of appeals win." | `1 in 5 denied` / `<1% appealed` / `44% of appeals win` / small: `Source: KFF, ACA Marketplace 2023` |
| 0:12-0:16 | Dashboard. Cursor clicks **Fight this denial**. | "So Overturn appeals for you." | `Overturn` logo |
| 0:16-0:26 | H live view (4x): agent signs in to the portal, opens the claim, reads the denial. Dashboard card fills: claim, CPT 72148, reason MN-01, deadline 180 days. | "An H computer-use agent logs into the insurer's portal and reads the denial, like you would." | `H agent · web-surfer-pro · 4x` |
| 0:26-0:36 | H live view (4x): agent on the public coverage policy page, highlights the criteria. Cut to evidence table filling with green ticks: "6+ weeks conservative therapy: 8 weeks PT + NSAIDs ✓", "Neurological deficit: documented ✓". | "Then it finds the insurer's own published criteria, and checks Jordan's records against every one." | criteria source URL visible |
| 0:36-0:44 | Dashboard: drafted letter citing each criterion. Cursor clicks **Approve and file**. | "Jordan reads the letter. Nothing is sent until Jordan approves it." | `You approve. Then it files.` |
| 0:44-0:51 | H live view (4x): agent pastes the letter, ticks confirm, submits. Confirmation `APL-xxxxxx` appears. | "The agent files the appeal and keeps the confirmation." | `Filed: APL-xxxxxx` |
| 0:51-0:56 | Agent re-checks the portal appeals page (4x): **Overturned - claim approved** in green, then the dashboard result. | "And it checks back on the decision for you." | `Overturned ✓` / small: `Insurer decision simulated for the demo` |
| 0:56-1:00 | End card. | "Overturn. Almost nobody appeals. Almost half who do, win." | `Overturn · built on H Agents API` |

Honesty rules for the cut: record only real runs (not `?mock=`) for agent and dashboard shots; the
insurer's decision is simulated, so its shot carries "Insurer decision simulated for the demo"; the follow-up is
an on-demand re-check, not a schedule, so never say "keeps checking".

Note: "44%" is the 2023 ACA Marketplace overturn rate (KFF). If the cut uses the Medicare Advantage
prior-authorisation figure instead, say "80% of appeals win" and change the source line to KFF 2024 MA.
Never mix the two in one sentence.

## Capture plan

| Footage | How | When |
|---|---|---|
| Portal stills and push-in (0:00) | Browser at 1920x1080, Cmd+Shift+5 screen recording, zoom in during the edit. | After step 2 (public URL) |
| H live view (0:16, 0:26, 0:44) | Screen-record the `agent_view_url` replay page for each session of a good run. Replays are available after the run, so record after a clean run, not live. | After step 10 |
| Dashboard (0:12, 0:36) | Screen-record the dashboard during the same good run. | Step 10 |
| Stat card, Day-14 card, end card | Generated motion cards (HyperFrames or a simple HTML page recorded). | Any time, in parallel |
| VO | Record on the laptop mic in a quiet corner, one take per line, 60 s total. Read the VO column aloud with a timer first; cut words if it runs over 58 s. | Before the edit |

## Edit

1. Lay the VO first; cut picture to the VO.
2. Speed agent footage so each segment fits its slot; label the speed.
3. Burn captions (judges often watch muted).
4. Export H.264 MP4, 1080p, under 50 MB.
5. Check: total 55-62 s; every on-screen number matches its source; plays with sound off and still makes sense.

## Live pitch (if a finalist, 17:15)

Same order as the video: denial (5 s), the three numbers (10 s), press Fight live and talk over the live
view; switch to the pre-recorded video if the session is still running at 60 s; end on the approve gate and
"Overturned".
