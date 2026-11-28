"""Local dashboard + orchestrator. Runs the pipeline in a background thread and exposes its state as JSON."""

import os
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from agent import steps
from agent.letter import draft_letter, match_evidence

STEP_NAMES = {
    "read": "Read the denial in the insurer portal",
    "criteria": "Find the insurer's published coverage criteria",
    "draft": "Match medical records and draft the appeal",
    "approve": "You review and approve",
    "file": "File the appeal in the portal",
    "status": "Follow up on the appeal status",
}

app = FastAPI(title="Overturn")
lock = threading.Lock()
state: dict[str, Any] = {}


def reset_state() -> None:
    with lock:
        state.clear()
        state.update(
            steps={k: {"name": v, "status": "waiting", "session": None, "view": None, "error": None}
                   for k, v in STEP_NAMES.items()},
            facts=None, criteria=None, evidence=[], letter=None, confirmation=None, appeal_status=None,
        )


reset_state()


def set_step(key: str, **fields: Any) -> None:
    with lock:
        state["steps"][key].update(fields)


def run_h(key: str, fn: Any, *args: Any) -> Any:
    set_step(key, status="running", error=None)
    try:
        result = fn(*args, on_start=lambda sid, view: set_step(key, session=sid, view=view))
    except Exception as exc:  # surfaced in the dashboard, never swallowed
        set_step(key, status="failed", error=str(exc))
        raise
    set_step(key, status="done")
    return result


def investigate() -> None:
    facts = run_h("read", steps.read_denial)
    with lock:
        state["facts"] = facts.model_dump()
    criteria = run_h("criteria", steps.find_criteria, facts)
    set_step("draft", status="running")
    evidence = match_evidence(criteria)
    letter = draft_letter(facts, criteria, evidence)
    with lock:
        state["criteria"] = criteria.model_dump()
        state["evidence"] = [{"criterion": e.criterion, "evidence": e.evidence, "met": e.met} for e in evidence]
        state["letter"] = letter
    set_step("draft", status="done")
    set_step("approve", status="running")


def file_and_follow_up(letter: str, approval: steps.Approval) -> None:
    claim_id = state["facts"]["claim_id"]
    conf = run_h("file", steps.file_appeal, claim_id, letter, approval)
    with lock:
        state["confirmation"] = conf.confirmation_number
    check()


def check() -> None:
    status = run_h("status", steps.check_status, state["confirmation"])
    with lock:
        state["appeal_status"] = status.status


def background(fn: Any, *args: Any) -> None:
    threading.Thread(target=lambda: _safe(fn, *args), daemon=True).start()


def _safe(fn: Any, *args: Any) -> None:
    try:
        fn(*args)
    except Exception:
        pass  # the failing step already recorded its error in state for the dashboard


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
        return state


@app.post("/api/run")
def run() -> dict[str, bool]:
    reset_state()
    background(investigate)
    return {"started": True}


class ApproveBody(BaseModel):
    letter: str


@app.post("/api/approve")
def approve(body: ApproveBody) -> dict[str, bool]:
    if state["steps"]["draft"]["status"] != "done" or not state["facts"]:
        raise HTTPException(409, "Nothing to approve yet")
    with lock:
        state["letter"] = body.letter
    set_step("approve", status="done")
    background(file_and_follow_up, body.letter, steps.approve(state["facts"]["claim_id"], body.letter))
    return {"approved": True}


@app.post("/api/check")
def recheck() -> dict[str, bool]:
    if not state["confirmation"]:
        raise HTTPException(409, "No appeal filed yet")
    background(check)
    return {"started": True}


@app.post("/api/demo/overturn")
def demo_overturn() -> dict[str, Any]:
    """Demo-only: plays the insurer's reviewer deciding the appeal in the mock portal."""
    if not state["confirmation"]:
        raise HTTPException(409, "No appeal filed yet")
    data = urllib.parse.urlencode({"key": os.environ["REVIEWER_KEY"], "confirmation": state["confirmation"]}).encode()
    with urllib.request.urlopen(f"{steps.portal_url()}/reviewer/decide", data, timeout=15) as resp:
        return {"ok": resp.status == 200}
