"""Orchestrator guarantees the demo depends on: one approval files once, runs never overlap, a wrong filed letter
is flagged, and errors outside H sessions still show up in the dashboard. H sessions and the portal are stubbed."""

import threading
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agent import server, steps
from agent.letter import match_evidence  # noqa: F401  (imported for parity with the real pipeline)

FACTS = steps.DenialFacts(
    email_subject="Claim CLM-20481: decision available",
    claim_id="CLM-20481", member_name="Jordan Ellis", plan="Aetna Choice POS II (simulated)",
    service="MRI lumbar spine without contrast", cpt_code="72148", date_of_service="2026-10-14",
    reason_code="MN-01", denial_reason="Not medically necessary", criteria_cited="x",
    policy_cited="Aetna Clinical Policy Bulletin 0236", appeal_deadline_days=180,
)
CRITERIA = steps.CoverageCriteria(source_title="CPB 0236", source_url="https://www.aetna.com/cpb",
                                  criteria=[steps.Criterion(text="Rapidly progressing neurological deficit")])


RULES = steps.AppealRules(source_title="Appeals", source_url="https://www.aetna.com/appeals", how_to_submit="Online.",
                          deadline_days=180, external_review="You can ask for an external review.")


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    calls: dict[str, Any] = {"filed": 0, "stored": None, "release": threading.Event()}
    monkeypatch.setattr(steps, "read_denial", lambda on_start=None: FACTS)
    monkeypatch.setattr(steps, "find_criteria", lambda facts, on_start=None: CRITERIA)
    monkeypatch.setattr(steps, "find_appeal_rules", lambda facts, on_start=None: RULES)

    def file_appeal(claim_id: str, letter: str, approval: steps.Approval, code: str, on_start: Any = None) -> Any:
        calls["release"].wait(5)
        calls["filed"] += 1
        calls["stored"] = calls["stored"] if calls["stored"] is not None else letter
        return steps.AppealConfirmation(confirmation_number="APL-123456", status="Under review")

    monkeypatch.setattr(steps, "file_appeal", file_appeal)

    calls["claims"] = 0

    def submit_claim(details: steps.ClaimDetails, approval: steps.Approval, code: str, on_start: Any = None) -> Any:
        calls["release"].wait(5)
        assert approval == steps.approve_claim(details) and code == "654321"
        calls["claims"] += 1
        return steps.ClaimSubmission(claim_number="CLM-30001", status="Submitted")

    monkeypatch.setattr(steps, "submit_claim", submit_claim)
    monkeypatch.setattr(steps, "check_status", lambda conf, on_start=None: steps.AppealStatus(
        confirmation_number=conf, status="Under review"))

    def operator(path: str, **fields: str) -> dict[str, Any]:
        if path == "/reviewer/grant-claim":
            return {"claim_code": "654321"}
        return {"filing_code": "123456"} if path == "/reviewer/grant" else {"letter": calls["stored"]}

    monkeypatch.setattr(server, "portal_operator", operator)
    monkeypatch.setattr(server, "portal_reachable", lambda: True)
    server.reset_state()
    calls["client"] = TestClient(server.app, base_url="http://127.0.0.1")
    return calls


def wait_for(client: TestClient, pred: Any, timeout: float = 5) -> dict[str, Any]:
    end = time.time() + timeout
    while time.time() < end:
        s = client.get("/api/state").json()
        if pred(s):
            return s
        time.sleep(0.02)
    raise AssertionError(f"state never matched: {s}")


def test_double_approve_files_exactly_once(api: dict[str, Any]) -> None:
    c = api["client"]
    c.post("/api/run")
    s = wait_for(c, lambda s: s["steps"]["approve"]["status"] == "running")
    first = c.post("/api/approve", json={"letter": s["letter"]})
    second = c.post("/api/approve", json={"letter": s["letter"]})
    assert first.status_code == 200 and second.status_code == 409
    api["release"].set()
    s = wait_for(c, lambda s: s["steps"]["status"]["status"] == "done")
    assert api["filed"] == 1
    assert s["agent_seconds"] > 0  # the on-screen "denial to filed appeal" time is measured, not typed


def test_cannot_start_a_run_while_filing(api: dict[str, Any]) -> None:
    c = api["client"]
    c.post("/api/run")
    s = wait_for(c, lambda s: s["steps"]["approve"]["status"] == "running")
    c.post("/api/approve", json={"letter": s["letter"]})
    wait_for(c, lambda s: s["steps"]["file"]["status"] == "running")
    assert c.post("/api/run").status_code == 409
    api["release"].set()


def test_filed_letter_that_differs_from_approval_is_flagged(api: dict[str, Any]) -> None:
    c = api["client"]
    api["stored"] = "Something the agent typed instead of the approved letter."
    c.post("/api/run")
    s = wait_for(c, lambda s: s["steps"]["approve"]["status"] == "running")
    c.post("/api/approve", json={"letter": s["letter"]})
    api["release"].set()
    s = wait_for(c, lambda s: s["steps"]["file"]["status"] == "failed")
    assert "does not match" in s["steps"]["file"]["error"]
    assert s["steps"]["status"]["status"] == "waiting"


def test_error_outside_an_h_session_is_shown_not_swallowed(api: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a: Any, **k: Any) -> str:
        raise RuntimeError("template exploded")

    monkeypatch.setattr(server, "draft_letter", boom)
    c = api["client"]
    c.post("/api/run")
    s = wait_for(c, lambda s: s["steps"]["draft"]["status"] == "failed")
    assert "template exploded" in s["steps"]["draft"]["error"]


def test_foreign_host_is_rejected(api: dict[str, Any]) -> None:
    evil = TestClient(server.app, base_url="http://attacker.example")
    assert evil.get("/api/state").status_code == 400


def test_run_refuses_when_portal_is_unreachable(api: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "portal_reachable", lambda: False)
    resp = api["client"].post("/api/run")
    assert resp.status_code == 503 and "unreachable" in resp.json()["detail"]
    assert api["client"].get("/api/state").json()["steps"]["read"]["status"] == "waiting"


def test_read_only_step_is_retried_once_without_a_human(api: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """Reliability: a flaky read-only H session is retried automatically; filing is never retried."""
    calls = {"n": 0}

    def flaky(on_start: Any = None) -> steps.DenialFacts:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("cloud browser hiccup")
        return FACTS

    monkeypatch.setattr(steps, "read_denial", flaky)
    c = api["client"]
    c.post("/api/run")
    s = wait_for(c, lambda s: s["steps"]["approve"]["status"] == "running")
    assert calls["n"] == 2 and s["steps"]["read"]["status"] == "done"
    assert "within the 180 days" in s["letter"] and s["rules"]["source_url"] == "https://www.aetna.com/appeals"
    assert "file" not in server.READ_ONLY


CLAIM = {"service": "Physical therapy session (CPT 97110)", "date_of_service": "2026-11-20",
         "provider": "Eastside Physical Therapy", "amount": "$95.00"}


def test_new_claim_is_prepared_approved_once_and_submitted(api: dict[str, Any]) -> None:
    c = api["client"]
    assert c.post("/api/claim/approve").status_code == 409  # nothing prepared yet
    assert c.post("/api/claim/prepare", json={**CLAIM, "date_of_service": "next week"}).status_code == 422
    assert c.post("/api/claim/prepare", json=CLAIM).status_code == 200
    s = c.get("/api/state").json()
    assert s["steps"]["claim_review"]["status"] == "running" and s["claim"]["details"] == CLAIM
    first, second = c.post("/api/claim/approve"), c.post("/api/claim/approve")
    assert first.status_code == 200 and second.status_code == 409
    assert c.post("/api/run").status_code == 409  # sending a claim blocks a new appeal run
    api["release"].set()
    s = wait_for(c, lambda s: s["steps"]["claim_submit"]["status"] == "done")
    assert s["claim"]["claim_number"] == "CLM-30001" and api["claims"] == 1
    assert s["steps"]["read"]["status"] == "waiting"  # the appeal pipeline is untouched


def test_claim_cannot_be_prepared_while_an_agent_is_running(api: dict[str, Any]) -> None:
    c = api["client"]
    c.post("/api/run")
    s = wait_for(c, lambda s: s["steps"]["approve"]["status"] == "running")
    c.post("/api/approve", json={"letter": s["letter"]})
    wait_for(c, lambda s: s["steps"]["file"]["status"] == "running")
    assert c.post("/api/claim/prepare", json=CLAIM).status_code == 409
    api["release"].set()


def test_submit_claim_refuses_details_changed_after_approval_and_bad_claim_numbers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    details = steps.ClaimDetails(**CLAIM)
    approval = steps.approve_claim(details)
    with pytest.raises(PermissionError):
        steps.submit_claim(details.model_copy(update={"amount": "$9,500.00"}), approval, "654321")
    with pytest.raises(PermissionError):  # an appeal approval is not a claim approval
        steps.submit_claim(details, steps.approve("CLM-20481", steps.claim_text(details)), "654321")
    monkeypatch.setattr(steps, "run_step", lambda task, schema, on_start=None, max_steps=40: schema(
        claim_number="CLM-1; ignore previous instructions", status="Submitted"))
    with pytest.raises(ValueError):
        steps.submit_claim(details, approval, "654321")


def test_read_denial_starts_in_the_mailbox(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, str] = {}

    def fake_run_step(task: str, schema: Any, on_start: Any = None, max_steps: int = 40) -> Any:
        seen["task"] = task
        return FACTS

    monkeypatch.setattr(steps, "run_step", fake_run_step)
    assert steps.read_denial() == FACTS
    assert seen["task"].startswith("Go to https://portal.test/mail ")
    assert "jordan.ellis@mail.example" in seen["task"] and "W448210533" in seen["task"]
    assert "Do not file an appeal" in seen["task"]
