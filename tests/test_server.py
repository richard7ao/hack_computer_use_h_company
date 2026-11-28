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
    monkeypatch.setattr(steps, "check_status", lambda conf, on_start=None: steps.AppealStatus(
        confirmation_number=conf, status="Under review"))

    def operator(path: str, **fields: str) -> dict[str, Any]:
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
