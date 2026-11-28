## Decisions

- [2026-11-28] Adversarial review: not fixed for the hackathon — step 5 does not upload records (H cloud browser has no local file; record is quoted in the letter instead).
- [2026-11-28] Adversarial review: not fixed — portal password is in agent prompts, not an H vault (time); password is random per run and rotated after recording.
- [2026-11-28] Adversarial review: not fixed — step 2 does not fetch appeal rights separately; the 180-day window comes from the denial letter in step 1.
- [2026-11-28] Adversarial review: not fixed — no login rate limit on the public portal; it holds only synthetic data and a random password.
- [2026-11-28] Mock mode (`?mock=`) is for design review only; the video uses real-run footage (screenplay honesty rules).
- [2026-11-28] Portal names Aetna only as a labelled simulation citing the real public CPB 0236; no Aetna branding, banner + noindex on every page.

## Patterns

- [2026-11-28] Every H step is one `hai-agents` session with a Pydantic `answer_schema`; anything filing is gated in the portal by a one-time code minted after approval.

## Gotchas

- [2026-11-28] Cloudflare quick tunnels expire without warning; `/api/run` now preflights the portal URL. Restart the tunnel and update `PORTAL_URL` in `.env`, then restart the dashboard.
- [2026-11-28] H sessions finish as `idle` (not `completed`) after answering; treat both as done.

## Open Questions
