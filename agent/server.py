"""Local dashboard + orchestrator. Runs the pipeline in a background thread and exposes its state as JSON."""

import copy
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

from agent import steps
from agent.letter import draft_letter, match_evidence

STEP_NAMES = {
    "read": "Find the denial in your inbox and read it",
    "criteria": "Find the insurer's published coverage criteria",
    "rules": "Find the insurer's published appeal rules",
    "draft": "Match medical records and draft the appeal",
    "approve": "You review and approve",
    "file": "File the appeal in the portal",
    "status": "Follow up on the appeal status",
}
# The new-claim flow lives beside the appeal pipeline: same step records (so run_h and busy() cover it), but the
# dashboard's appeal rail only shows STEP_NAMES.
CLAIM_STEP_NAMES = {
    "claim_review": "You review the new claim",
    "claim_submit": "Send the claim in the portal",
}
WAITING_ON_YOU = {"approve", "claim_review"}  # 'running' here means waiting for the customer, not an agent

app = FastAPI(title="Overturn", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])  # blocks DNS rebinding
lock = threading.Lock()
state: dict[str, Any] = {}


def reset_state() -> None:
    with lock:
        state.clear()
        state.update(
            run_id=state.get("run_id", 0) + 1 if state else 1,
            steps={k: {"name": v, "status": "waiting", "session": None, "view": None, "error": None}
                   for k, v in {**STEP_NAMES, **CLAIM_STEP_NAMES}.items()},
            claim={"details": None, "claim_number": None},
            facts=None, criteria=None, rules=None, evidence=[], letter=None, confirmation=None, appeal_status=None,
            agent_seconds=0.0,  # measured H agent time up to the filed appeal; excludes time waiting on you
        )


reset_state()


def busy() -> bool:
    """True while an H session or the drafting step is in flight (approval steps 'running' only wait for you)."""
    return any(v["status"] == "running" for k, v in state["steps"].items() if k not in WAITING_ON_YOU)


def set_step(key: str, **fields: Any) -> None:
    with lock:
        state["steps"][key].update(fields)


READ_ONLY = {"read", "criteria", "rules", "status"}  # safe to retry: they never change anything in the portal
RETRIES = 1


def run_h(key: str, fn: Any, *args: Any) -> Any:
    set_step(key, status="running", error=None)
    started = time.monotonic()
    attempts = 1 + (RETRIES if key in READ_ONLY else 0)
    for attempt in range(1, attempts + 1):
        try:
            result = fn(*args, on_start=lambda sid, view: set_step(key, session=sid, view=view))
            break
        except Exception as exc:  # surfaced in the dashboard, never swallowed
            if attempt < attempts:
                set_step(key, error=f"Retrying after: {exc}")
                continue
            set_step(key, status="failed", error=str(exc))
            raise
    set_step(key, status="done")
    if key in ("read", "criteria", "rules", "file"):
        with lock:
            state["agent_seconds"] += time.monotonic() - started
    return result


def investigate() -> None:
    facts = run_h("read", steps.read_denial)
    with lock:
        state["facts"] = facts.model_dump()
    with ThreadPoolExecutor(max_workers=2) as pool:  # two H agents browse aetna.com at the same time
        criteria_job = pool.submit(run_h, "criteria", steps.find_criteria, facts)
        rules_job = pool.submit(run_h, "rules", steps.find_appeal_rules, facts)
        criteria, rules = criteria_job.result(), rules_job.result()
    set_step("draft", status="running")
    evidence = match_evidence(criteria)
    letter = draft_letter(facts, criteria, evidence, rules)
    with lock:
        state["criteria"] = criteria.model_dump()
        state["rules"] = rules.model_dump()
        state["evidence"] = [{"criterion": e.criterion, "evidence": e.evidence, "met": e.met} for e in evidence]
        state["letter"] = letter
    set_step("draft", status="done")
    set_step("approve", status="running")


def portal_operator(path: str, **fields: str) -> dict[str, Any]:
    """Operator-only portal calls (filing codes, stored-letter check, demo reviewer). Key never reaches an agent."""
    data = urllib.parse.urlencode({"key": os.environ["REVIEWER_KEY"], **fields}).encode()
    with urllib.request.urlopen(f"{steps.portal_url()}{path}", data, timeout=15) as resp:
        return json.loads(resp.read())


def same_text(a: str, b: str) -> bool:
    return " ".join(a.split()) == " ".join(b.split())


def file_and_follow_up(claim_id: str, letter: str, approval: steps.Approval) -> None:
    code = portal_operator("/reviewer/grant", claim_id=claim_id)["filing_code"]
    conf = run_h("file", steps.file_appeal, claim_id, letter, approval, code)
    stored = portal_operator("/reviewer/appeal", confirmation=conf.confirmation_number)
    with lock:
        state["confirmation"] = conf.confirmation_number
    if not same_text(stored["letter"], letter):
        set_step("file", status="failed", error="The filed letter does not match the letter you approved.")
        return
    check()


def check() -> None:
    status = run_h("status", steps.check_status, state["confirmation"])
    with lock:
        state["appeal_status"] = status.status


def submit_new_claim(details: steps.ClaimDetails, approval: steps.Approval) -> None:
    code = portal_operator("/reviewer/grant-claim")["claim_code"]
    result = run_h("claim_submit", steps.submit_claim, details, approval, code)
    with lock:
        state["claim"]["claim_number"] = result.claim_number


def background(fn: Any, *args: Any) -> None:
    threading.Thread(target=lambda: _safe(fn, *args), daemon=True).start()


def _safe(fn: Any, *args: Any) -> None:
    try:
        fn(*args)
    except Exception as exc:
        with lock:  # run_h already marked its own step; anything else still running is marked here
            for step in state["steps"].values():
                if step["status"] == "running" and not any(step is state["steps"][k] for k in WAITING_ON_YOU):
                    step.update(status="failed", error=step["error"] or str(exc))


@app.get("/")
def index() -> FileResponse:
    return FileResponse(Path(__file__).with_name("dashboard.html"))


@app.get("/mock_run.json")
def mock_run() -> FileResponse:
    path = Path(__file__).with_name("mock_run.json")
    if not path.exists():
        raise HTTPException(404, "No captured run")
    return FileResponse(path)


@app.get("/api/state")
def get_state() -> dict[str, Any]:
    with lock:
        return copy.deepcopy(state)


def portal_reachable() -> bool:
    """Quick tunnels expire; an H agent pointed at a dead URL loops for its whole step budget."""
    try:
        with urllib.request.urlopen(f"{steps.portal_url()}/", timeout=10) as resp:
            return resp.status == 200
    except Exception:
        return False


@app.post("/api/run")
def run() -> dict[str, bool]:
    with lock:
        if busy():
            raise HTTPException(409, "A run is already in progress")
    if not portal_reachable():
        raise HTTPException(503, f"The insurer portal at {steps.portal_url()} is unreachable; restart the tunnel.")
    reset_state()
    background(investigate)
    return {"started": True}


class ApproveBody(BaseModel):
    letter: str


@app.post("/api/approve")
def approve(body: ApproveBody) -> dict[str, bool]:
    with lock:  # check-and-set in one critical section: a double click cannot file twice
        if state["steps"]["approve"]["status"] != "running" or not state["facts"]:
            raise HTTPException(409, "Nothing waiting for approval")
        state["steps"]["approve"]["status"] = "done"
        state["letter"] = body.letter
        claim_id = state["facts"]["claim_id"]
    background(file_and_follow_up, claim_id, body.letter, steps.approve(claim_id, body.letter))
    return {"approved": True}


@app.post("/api/claim/prepare")
def claim_prepare(body: steps.ClaimDetails) -> dict[str, bool]:
    with lock:
        if busy():
            raise HTTPException(409, "A step is still running")
        state["claim"] = {"details": body.model_dump(), "claim_number": None}
        state["steps"]["claim_review"].update(status="running", error=None)
        state["steps"]["claim_submit"].update(status="waiting", session=None, view=None, error=None)
    return {"prepared": True}


@app.post("/api/claim/approve")
def claim_approve() -> dict[str, bool]:
    with lock:  # check-and-set in one critical section: a double click cannot send the claim twice
        if state["steps"]["claim_review"]["status"] != "running" or not state["claim"]["details"]:
            raise HTTPException(409, "No claim waiting for approval")
        if busy():
            raise HTTPException(409, "A step is still running")
        state["steps"]["claim_review"]["status"] = "done"
        state["steps"]["claim_submit"]["status"] = "running"  # busy() from now, before the code is even minted
        details = steps.ClaimDetails(**state["claim"]["details"])
    background(submit_new_claim, details, steps.approve_claim(details))
    return {"approved": True}


@app.post("/api/check")
def recheck() -> dict[str, bool]:
    with lock:
        if not state["confirmation"] or busy():
            raise HTTPException(409, "No filed appeal, or a step is still running")
        state["steps"]["status"]["status"] = "running"
    background(check)
    return {"started": True}


@app.post("/api/demo/overturn")
def demo_overturn() -> dict[str, Any]:
    """Demo-only: plays the insurer's reviewer deciding the appeal in the simulated portal."""
    if not state["confirmation"]:
        raise HTTPException(409, "No appeal filed yet")
    return portal_operator("/reviewer/decide", confirmation=state["confirmation"])
