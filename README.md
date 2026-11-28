# Overturn

**An H computer-use agent that fights your health-insurance denial.**
Built at the H Company Computer Use Agents Hackathon, London, 28 Nov 2026. Theme: improve the customer experience.

> Almost nobody appeals. In Medicare, four in five who do, win. Overturn does the appeal for you.

| | |
|---|---|
| In-network claims denied, HealthCare.gov insurers, 2023 | nearly **1 in 5** |
| Denied claims that are appealed | **under 1%** |
| Appealed Medicare Advantage prior-authorization denials overturned, 2024 | **80.7%** |
| Appealed ACA Marketplace denials overturned, 2023 | **44%** |

Sources: KFF analyses of HealthCare.gov insurer data (2023) and Medicare Advantage prior authorization data (2024).

## What it does

Overturn runs the whole claim journey on the H Agents API, with the customer approving every submission:

1. **Claim intake.** You describe the accident once. An H agent opens your inbox, reads the clinic's itemised bill and drafts the claim.
2. **Filing.** After you approve, the agent files the claim on the insurer's member portal and emails a confirmation.
3. **Watching.** The agent checks the claim in the portal until the insurer decides.
4. **Appealing.** On a denial the appeal starts on its own: one agent reads the denial, then two agents work in parallel on the insurer's real public site, one reading the exact coverage policy cited (Aetna Clinical Policy Bulletin 0236), the other reading Aetna's appeal rules. Your records are matched to every criterion and each sentence of the letter is cited.
5. **Filing the appeal.** You approve the letter; the agent files it with a one-time code that only exists after approval, and Overturn verifies the portal stored exactly the approved letter.
6. **Following up.** The agent returns to the portal and reads the decision.

Measured on a real end-to-end run: **9 min 31 s of agent work, 2 clicks from you.** Unattended back-to-back runs: 4/4 passed with no human rescue (`docs/reliability.md`).

## The scenario is simulated, the policy is real

The member portal, the claim, the patient and the insurer's final decision are simulated, with synthetic data and a
"not affiliated with Aetna" banner on every page. The coverage criteria are Aetna's real, public
[Clinical Policy Bulletin 0236](https://www.aetna.com/cpb/medical/data/200_299/0236.html), which the agent reads live.

## Run it

Requires Python 3.12, [uv](https://docs.astral.sh/uv/), `cloudflared`, and an H Agents API key.

```bash
uv sync
cp .env.example .env        # HAI_API_KEY, PORTAL_PASSWORD, REVIEWER_KEY, PORTAL_URL
uv run --env-file .env uvicorn portal.app:app --port 8701          # simulated insurer portal
cloudflared tunnel --url http://127.0.0.1:8701                       # H's browser runs in H's cloud: put the URL in PORTAL_URL
uv run --env-file .env uvicorn agent.server:app --port 8702          # Overturn dashboard: http://127.0.0.1:8702
uv run pytest                                                        # 48 tests
```

`http://127.0.0.1:8702/?mock=review` replays a captured real run without calling the API.

## How it is built

| Part | What |
|---|---|
| `agent/steps.py` | One `hai-agents` session per step (`h/web-surfer-pro`), each with a Pydantic `answer_schema`, so every step returns typed, validated data. |
| `agent/letter.py` | Evidence matching (a criterion is claimed only if the record supports every concept it requires) and the letter. |
| `agent/server.py` | Orchestrator and dashboard API: run locking, one approval files once, filed-letter verification, portal preflight. |
| `agent/dashboard.html` | The customer's view: a journey bar, the agent's live screen (latest H screenshot, URL, cursor), review grid with citations, the letter as a document, approve gate, result. |
| `portal/app.py` | Simulated insurer portal: login, claims, denial letter, appeal form gated by a one-time filing code. |
| `video/` | The 60 s demo: motion-graphics problem section, real agent screenshots pulled from the H API, ElevenLabs voice-over. |

## Safety

- Filing is gated in the portal, not just the UI: only the post-approval step receives a filing code.
- The filed letter is compared with the approved letter; a mismatch fails the step.
- Criteria are accepted only from the insurer's own site (`aetna.com`); web text cannot close the letter block in the filing prompt.
