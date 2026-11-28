"""Local dashboard + orchestrator. Runs the pipeline in a background thread and exposes its state as JSON."""

import copy
import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
import time
import urllib.parse
from urllib.parse import urlparse
import urllib.request
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from agent import screens, steps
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
    "intake": "Read the clinic's bill in your inbox",
    "claim_review": "You review the new claim",
    "claim_submit": "Send the claim in the portal",
    "email": "Email the claim confirmation",
    "watch": "Watch the claim until the insurer decides",
}
WATCH_CHECKS = 4  # check sessions before giving up on a decision
WATCH_INTERVAL_S = 20.0  # wait between checks; the portal decides ADJUDICATE_AFTER_S (45 s) after submission
DECIDED = {"Denied", "Approved"}
PAID = "Paid, no appeal needed"
WAITING_ON_YOU = {"approve", "claim_review"}  # 'running' here means waiting for the customer, not an agent

app = FastAPI(title="Overturn", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])  # blocks DNS rebinding


@app.middleware("http")
async def same_origin_posts(request: Request, call_next):  # type: ignore[no-untyped-def]
    """Blocks cross-site form posts: a browser POST from another page carries that page's Origin."""
    origin = request.headers.get("origin")
    if request.method == "POST" and origin and urlparse(origin).hostname not in ("127.0.0.1", "localhost"):
        return JSONResponse({"detail": "Cross-origin request refused"}, status_code=403)
    return await call_next(request)
lock = threading.Lock()
state: dict[str, Any] = {}


def reset_state(mode: str = "appeal") -> None:
    with lock:
        run_id = state.get("run_id", 0) + 1
        state.clear()
        state.update(
            run_id=run_id, mode=mode,  # 'full' = bill -> claim -> watch -> appeal; 'appeal' starts at the denial
            steps={k: {"name": v, "status": "waiting", "session": None, "view": None, "error": None}
                   for k, v in {**STEP_NAMES, **CLAIM_STEP_NAMES}.items()},
            claim={"details": None, "claim_number": None},
            watch=[], claim_status=None, outcome=None,  # full flow: each status check, the latest one, and the end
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


READ_ONLY = {"read", "criteria", "rules", "status", "intake", "watch"}  # safe to retry: they change nothing
RETRIES = 1
TIMED = {"read", "criteria", "rules", "file", "intake", "claim_submit", "email", "watch"}  # H time on the way to filing


def run_h(key: str, fn: Any, *args: Any, finish: bool = True) -> Any:
    """finish=False leaves the step 'running' (so busy() stays true) for a caller that hands over with handoff()."""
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
    if finish:
        set_step(key, status="done")
    if key in TIMED:
        with lock:
            state["agent_seconds"] += time.monotonic() - started
    return result


def handoff(done: str, nxt: str) -> None:
    """Mark one step done and the next running in one critical section, so no run can start in between."""
    with lock:
        state["steps"][done]["status"] = "done"
        state["steps"][nxt].update(status="running", error=None)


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
    with lock:
        full = state["mode"] == "full"
    result = run_h("claim_submit", steps.submit_claim, details, approval, code, finish=not full)
    with lock:
        state["claim"]["claim_number"] = result.claim_number
    if full:
        handoff("claim_submit", "email")
        run_h("email", steps.send_confirmation, result.claim_number, details, approval, finish=False)
        handoff("email", "watch")
        watch_claim(result.claim_number)


def intake(incident: dict[str, str]) -> None:
    """Full flow, step 1: the bill gives the facts; anything the customer typed in the accident form is kept."""
    def read_and_merge(on_start: Any = None) -> steps.ClaimDetails:  # inside run_h, so a bad merge shows on the step
        bill = steps.read_bill(on_start=on_start)
        # the incident narrative only ever comes from the customer's form, never from the bill an agent read
        bill_fields = bill.model_copy(update={"incident": ""}).model_dump()
        return steps.ClaimDetails(**{**bill_fields, **{k: v for k, v in incident.items() if v}})

    details = run_h("intake", read_and_merge)
    with lock:
        state["claim"] = {"details": details.model_dump(), "claim_number": None}
        state["steps"]["claim_review"].update(status="running", error=None)


def watch_claim(claim_number: str) -> None:
    """Poll the claim until the insurer decides; the step stays 'running' through the waits so no run can start."""
    for i in range(WATCH_CHECKS):
        if i:
            time.sleep(WATCH_INTERVAL_S)
        status = run_h("watch", steps.check_claim, claim_number, finish=False).status
        with lock:
            state["watch"].append({"t": time.time(), "status": status})
            state["claim_status"] = status
        if status == "Denied":
            handoff("watch", "read")  # straight into the appeal pipeline
            investigate()
            return
        if status == "Approved":
            with lock:
                state["outcome"] = PAID
            set_step("watch", status="done")
            return
    set_step("watch", status="failed", error=f"The insurer had not decided after {WATCH_CHECKS} checks. Try again later.")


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


MOCK_FRAMES = Path(__file__).resolve().parent.parent / "video" / "out" / "frames"


@app.get("/mock_frames/{folder}/{file}")
def mock_frame(folder: str, file: str) -> FileResponse:
    """Screenshots captured from a real run, for ?mock= design review. Strict names: no paths, PNG only."""
    path = MOCK_FRAMES / folder / file
    if not (re.fullmatch(r"[a-z_]{1,32}", folder) and re.fullmatch(r"\d{3}\.png", file) and path.is_file()):
        raise HTTPException(404, "No such frame")
    return FileResponse(path, media_type="image/png")


# session id -> (observation count, meta, png bytes, raw events): an unchanged session is never downloaded twice
screen_cache: dict[str, tuple[int, dict[str, Any], bytes | None, list[dict]]] = {}


def latest_screen(key: str, with_image: bool) -> tuple[dict[str, Any], bytes | None]:
    """Latest screenshot an H step's agent saw. Network calls happen outside the state lock."""
    if key not in STEP_NAMES and key not in CLAIM_STEP_NAMES:
        raise HTTPException(404, "Unknown step")
    with lock:
        session = state["steps"][key]["session"]
    if not session:
        raise HTTPException(404, "This step has no agent session yet")
    count, meta, png, known = screen_cache.get(session, (0, {}, None, []))
    try:
        evts = screens.events(session, known, timeout=10)
        obs = screens.observations(evts)
        if not obs:
            raise HTTPException(404, "The agent has not taken a screenshot yet")
        if len(obs) != count:
            last = obs[-1]
            meta = {"url": last["url"], "title": last["title"], "cursor": last["cursor"],
                    "viewport": last["viewport"], "n": len(obs) - 1}
            png = None
        if with_image and png is None:
            png = screens.get(obs[-1]["image"], timeout=15)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"Could not load the agent's screen from H ({type(exc).__name__})")
    screen_cache[session] = (len(obs), meta, png, evts)
    return meta, png


@app.get("/api/screen/{step_key}/meta")
def screen_meta(step_key: str) -> dict[str, Any]:
    return latest_screen(step_key, with_image=False)[0]


@app.get("/api/screen/{step_key}")
def screen(step_key: str) -> Response:
    _, png = latest_screen(step_key, with_image=True)
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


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


def start(mode: str, fn: Any, *args: Any) -> dict[str, bool]:
    with lock:
        if busy():
            raise HTTPException(409, "A run is already in progress")
    if not portal_reachable():
        raise HTTPException(503, f"The insurer portal at {steps.portal_url()} is unreachable; restart the tunnel.")
    reset_state(mode)
    background(fn, *args)
    return {"started": True}


@app.post("/api/run")
def run() -> dict[str, bool]:
    return start("appeal", investigate)


class FullBody(BaseModel):
    """The accident form. Blank fields are read from the clinic's bill by the intake agent."""

    incident: str = Field(default="", max_length=1000)
    service: str = Field(default="", max_length=200)
    date_of_service: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    provider: str = Field(default="", max_length=200)
    amount: str = Field(default="", max_length=40)


@app.post("/api/full")
def run_full(body: FullBody | None = None) -> dict[str, bool]:
    fields = {k: v.strip() for k, v in (body or FullBody()).model_dump().items()}
    return start("full", intake, fields)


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
        if state["mode"] == "full":  # the full flow's claim is the one on screen; never swap it before approval
            raise HTTPException(409, "The full flow owns the claim; start an appeal-only run to send a separate claim")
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
