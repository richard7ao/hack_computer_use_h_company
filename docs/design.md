# Overturn: an agent that fights your insurance denial

Design doc, H Company Computer Use Agents Hackathon, London, 28 Nov 2026.
Theme: "how can AI agents improve the customer experience?" Submissions close 16:00 GMT.
Solo build. Required tech: H Agents API (`hai-agents`).

## The customer frustration

A denied claim is the worst moment in an insurance customer's life with their insurer. The fix exists and
mostly works, but almost nobody uses it:

- HealthCare.gov insurers denied nearly 1 in 5 in-network claims in 2023 (KFF).
- Fewer than 1% of denied claims are appealed (KFF, ACA Marketplace 2023 and 2024).
- When people do appeal, many win: 44% of appealed ACA Marketplace denials were overturned in 2023, and 80.7%
  of appealed Medicare Advantage prior-authorisation denials in 2024 (KFF).

Pitch line: **"Almost nobody appeals. In Medicare, four in five who do, win. Overturn does the appeal for you."** (80.7%, Medicare Advantage, KFF 2024; 44%, ACA Marketplace, KFF 2023)

Why people don't appeal: the work is scattered across a portal with no API (denial letter, explanation of
benefits, appeal form), the insurer's own published coverage criteria, and their medical records, then a
deadline and weeks of chasing.

## Landscape

Counterforce Health, Claimable, Fight Health Insurance and Sheer Health draft appeal letters from a denial
the patient uploads. None of the 56 past H hackathon projects touch insurance. The gap Overturn fills is the
legwork around the letter: get the documents out of the portal, find the criteria on the public web, submit,
and chase. That legwork is computer use.

Signal from the Paris winners (H Companion, Rio, Player Two): two of three used computer use "to teach
rather than replace the user". Overturn keeps the customer in control: they see every step live and approve
the letter before anything is filed.

## What we build (approach A, full loop)

```
 customer clicks "Fight this denial"
          |
 [1] H agent -> mock insurer portal: log in, open the claim, read the denial letter   -> DenialFacts (typed)
 [2] H agent -> real public web: find the coverage criteria the denial cites,
                and the customer's appeal rights                                      -> Criteria[] + URLs
 [3] match criteria to the customer's medical record, draft the appeal letter         -> Letter + evidence table
 [4] customer reviews and approves in the dashboard (nothing is filed before this)
 [5] H agent -> portal: file the appeal, upload records, return confirmation number    -> Confirmation
 [6] H agent -> portal: check appeal status (follow-up, scheduled)                     -> Status
```

### Parts

| Part | What | Notes |
|---|---|---|
| `portal/` | Mock portal for a fictional insurer, "Bramble Health". Login, claims list, claim page with denial letter, "File an appeal" form with file upload, appeal status page, hidden reviewer page to flip status for the demo. | FastAPI + server-rendered HTML + SQLite. Plain semantic HTML and visible labels so Holo grounds clicks reliably. Fictional brand only. |
| `agent/` | Orchestrator. One function per step, each a `hai-agents` session with `answer_schema=` (Pydantic) so every step returns typed data. | Agent `h/web-surfer-pro`. Portal login via an H vault (agent never sees the password) or, as fallback, in the task text with demo credentials. |
| `dashboard/` | Local page the judges watch: pipeline steps with state, link to each session's `agent_view_url` (live view or replay), evidence table (criterion, record evidence, met yes/no, source URL), letter editor, Approve button, status. | Served by the same FastAPI app as the orchestrator. |
| `fixtures/` | Demo case: denial letter, the customer's medical record summary. | Case chosen so the record clearly meets the published criteria. |

### Demo case

Lumbar spine MRI denied as "not medically necessary". The record shows 8 weeks of conservative treatment
(physical therapy, NSAIDs) and a new neurological deficit. That meets the criteria in public Medicare coverage
guidance and in commercial insurers' published imaging policies. Step 2 finds and cites the real public
criteria page; the agent returns its URL so the letter cites a real source.

### Step 3 drafting

Drafting is a judgment call, so a model does it: Claude via the Anthropic API when `ANTHROPIC_API_KEY` is set
(cost: cents per letter, needs Richard's go-ahead). Fallback: a deterministic letter template filled from the
typed outputs of steps 1 and 2 (denial facts, criteria, evidence). The demo works on the fallback alone.

## Hard constraints

- H's browser runs in H's cloud, so the portal must be on a public URL. Options: a quick tunnel from this
  laptop (state stays local, one process), or Vercel. **Either one publishes the portal: waits for Richard's
  yes.**
- No real insurer, no real patient data. Fictional insurer brand; synthetic medical record.
- Nothing is filed without the customer's Approve click (step 4 gates step 5 in code, not just in the UI).

## Timeline (today, GMT)

| Time | Deliverable | Check |
|---|---|---|
| 10:50-11:30 | Portal: login, claims, denial, appeal form + upload, status, reviewer flip. Public URL. | Open the public URL, log in, file an appeal by hand. |
| 11:30-12:30 | Steps 1 and 5 against the portal, typed outputs. | One real H session each returns the expected `DenialFacts` / confirmation number. |
| 12:30-13:30 | Step 2 policy research, step 3 drafting. | Session returns criteria with a real URL; letter cites it. |
| 13:30-14:30 | Dashboard with live-view links, evidence table, Approve gate, status. | Full run clicked through in the browser. |
| 14:30-15:15 | Two end-to-end runs. Record a backup screen video of a good run. | Video plays; both runs end with "Overturned". |
| 15:15-15:50 | README, 3-minute pitch, submission. | Submitted before 16:00. |

## Risks

| Risk | Mitigation |
|---|---|
| H sessions take minutes; demo slot is short. | Pre-run the slow research step; show replays via `agent_view_url`; backup video. |
| Agent misclicks on the portal. | Simple semantic HTML, large labelled controls, one action per page. `max_steps` cap. |
| Public criteria page changes or blocks the cloud browser. | Record the URL from a good run; letter template can cite it. |
| Free plan limits (3 concurrent sessions, 60M tokens/month). | Steps run in sequence; well under limits. |

## The assignment

Before writing any agent code: sign in at platform.hcompany.ai, create an API key, and run the quickstart
(`client.run_session(agent="h/web-surfer-flash", messages=...)`) once to confirm the key and see a live view.

## Not done in this session

- Premise check and cross-model second opinion (office-hours phases 3 and 3.5) were skipped for time.
- Real portal integrations, real fax or mail submission, and non-health insurance are out of scope today.

Sources: KFF claims denials and appeals in ACA Marketplace plans (2024); KFF HealthCare.gov insurers denied
nearly 1 in 5 in-network claims (2023); KFF Medicare Advantage prior authorization determinations (2024).
