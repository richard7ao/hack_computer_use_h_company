"""Reliability soak: N full unattended runs through the real dashboard API, no human rescue.

Each run: reset portal -> Fight -> wait for approval -> approve the drafted letter -> wait for filing and the first
status check -> reviewer decides -> re-check -> expect "Overturned - claim approved". Results go to docs/reliability.md.
With --full each run starts at the clinic's bill: reset portal (mode=full) -> POST /api/full with the accident form ->
approve the claim -> the agent files it, emails, watches it until Denied -> the appeal pipeline as above.
Usage: uv run --env-file .env python scripts/soak.py 5 [--full]
"""

import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DASH = "http://127.0.0.1:8702"
TIMEOUT_S = 900


def post(url: str, data: dict | None = None, form: bool = False) -> dict:
    if form:
        body, headers = urllib.parse.urlencode(data or {}).encode(), {}
    else:
        body, headers = (json.dumps(data).encode() if data is not None else b""), {"Content-Type": "application/json"}
    with urllib.request.urlopen(urllib.request.Request(url, body, headers, method="POST"), timeout=30) as resp:
        return json.loads(resp.read() or b"{}")


def state() -> dict:
    with urllib.request.urlopen(f"{DASH}/api/state", timeout=10) as resp:
        return json.loads(resp.read())


def wait(pred, label: str, deadline: float) -> dict:  # type: ignore[no-untyped-def]
    while time.monotonic() < deadline:
        s = state()
        failed = {k: v["error"] for k, v in s["steps"].items() if v["status"] == "failed"}
        if failed:
            raise RuntimeError(f"{label}: step failed {failed}")
        if pred(s):
            return s
        time.sleep(2)
    raise TimeoutError(f"{label}: timed out")


ACCIDENT = ("Cycling accident on 2 Sep 2026: fell on my left side on Mile End Road. Lower back pain radiating down my "
            "left leg; GP referred me for an MRI after 6 weeks of physio.")


def one_run(full: bool = False) -> dict:
    t0 = time.monotonic()
    deadline = t0 + TIMEOUT_S * (2 if full else 1)
    post(f"{os.environ['PORTAL_URL']}/reviewer/reset",
         {"key": os.environ["REVIEWER_KEY"], "mode": "full" if full else "appeal"}, form=True)
    if full:
        post(f"{DASH}/api/full", {"incident": ACCIDENT})
        wait(lambda s: s["steps"]["claim_review"]["status"] == "running", "to claim approval", deadline)
        post(f"{DASH}/api/claim/approve")
    else:
        post(f"{DASH}/api/run")
    s = wait(lambda s: s["steps"]["approve"]["status"] == "running", "to approval", deadline)
    to_approval = time.monotonic() - t0
    post(f"{DASH}/api/approve", {"letter": s["letter"]})
    s = wait(lambda s: s["steps"]["status"]["status"] == "done", "filing", deadline)
    post(f"{DASH}/api/demo/overturn")
    post(f"{DASH}/api/check")
    s = wait(lambda s: s["steps"]["status"]["status"] == "done" and s["appeal_status"] == "Overturned - claim approved",
             "final status", deadline)
    retried = [k for k, v in s["steps"].items() if (v["error"] or "").startswith("Retrying")]
    return {"ok": True, "to_approval_s": round(to_approval), "total_s": round(time.monotonic() - t0),
            "agent_s": round(s["agent_seconds"]), "met": sum(e["met"] for e in s["evidence"]),
            "confirmation": s["confirmation"], "retried": retried}


def main() -> None:
    full = "--full" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--full"]
    n = int(args[0]) if args else 5
    results = []
    for i in range(1, n + 1):
        try:
            r = one_run(full)
        except Exception as exc:  # recorded, never hidden: a failure is part of the result
            r = {"ok": False, "error": str(exc)[:200]}
        results.append(r)
        print(f"run {i}/{n}: {r}", flush=True)
    ok = [r for r in results if r["ok"]]
    lines = [
        "# Reliability soak", "",
        f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC. {len(ok)}/{n} full unattended runs succeeded "
        + ("(bill -> claim approve -> file -> watch -> Denied -> " if full else "(Fight -> ")
        + "approve -> file -> follow-up -> Overturned), no human intervention.", "",
        "| Run | Result | To approval | Agent time | Total | Criteria met | Confirmation | Auto-retries |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(results, 1):
        lines.append(f"| {i} | pass | {r['to_approval_s']} s | {r['agent_s']} s | {r['total_s']} s | {r['met']} | "
                     f"{r['confirmation']} | {', '.join(r['retried']) or 'none'} |" if r["ok"] else
                     f"| {i} | **fail** | | | | | | {r['error']} |")
    Path("docs/reliability.md").write_text("\n".join(lines) + "\n")
    print(f"{len(ok)}/{n} passed -> docs/reliability.md")


if __name__ == "__main__":
    main()
