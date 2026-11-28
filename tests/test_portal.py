"""The H agent depends on this flow: sign in, read the denial, file an appeal, see it overturned."""

import importlib
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTAL_DB", str(tmp_path / "portal.db"))
    import portal.app as portal_app

    importlib.reload(portal_app)
    return TestClient(portal_app.app, base_url="https://testserver"), portal_app


def login(c, password="test-pass"):
    return c.post("/login", data={"member_id": "W448210533", "password": password}, follow_redirects=False)


def test_claims_require_login(client):
    c, _ = client
    assert c.get("/claims", follow_redirects=False).status_code == 303


def test_wrong_password_rejected(client):
    c, _ = client
    assert login(c, "nope").headers["location"] == "/?error=1"
    assert c.get("/claims", follow_redirects=False).status_code == 303


def test_full_appeal_flow_ends_overturned(client):
    c, _ = client
    assert login(c).status_code == 303
    detail = c.get("/claims/CLM-20481").text
    assert "MN-01" in detail and "File an appeal" in detail

    letter = "I am appealing the denial of claim CLM-20481. " * 3
    code = c.post("/reviewer/grant", data={"key": "test-key", "claim_id": "CLM-20481"}).json()["filing_code"]
    resp = c.post("/claims/CLM-20481/appeal", data={"letter": letter, "confirm": "yes", "filing_code": code},
                  files=[("documents", ("record.txt", b"8 weeks PT", "text/plain"))])
    assert "Appeal received" in resp.text
    confirmation = resp.text.split('id="confirmation">')[1].split("<")[0]
    assert "Under review" in c.get("/appeals").text

    assert c.post("/reviewer/decide", data={"key": "wrong", "confirmation": confirmation}).status_code == 403
    assert c.post("/reviewer/appeal", data={"key": "test-key", "confirmation": confirmation}).json()["letter"] == letter
    assert c.post("/reviewer/decide", data={"key": "test-key", "confirmation": confirmation}).status_code == 200
    assert "Overturned - claim approved" in c.get("/appeals").text
    assert "Approved on appeal" in c.get("/claims").text


def test_appeal_without_confirmation_is_not_filed(client):
    c, _ = client
    login(c)
    resp = c.post("/claims/CLM-20481/appeal", data={"letter": "x" * 80})
    assert "Appeal not submitted" in resp.text
    assert "You have no appeals" in c.get("/appeals").text


def test_every_page_says_simulated_and_is_not_indexed(client):
    """The portal names a real insurer, so it must never pass for the real thing or be indexed."""
    c, _ = client
    resp = c.get("/")
    assert "Not affiliated with or endorsed by Aetna" in resp.text
    assert resp.headers["x-robots-tag"] == "noindex, nofollow"
    login(c)
    assert "NOT ISSUED BY AETNA" in c.get("/claims/CLM-20481").text


def test_appeal_without_a_filing_code_is_refused(client):
    """Only the approved filing step gets a code, so the read and status agents cannot file."""
    c, _ = client
    login(c)
    resp = c.post("/claims/CLM-20481/appeal", data={"letter": "x" * 80, "confirm": "yes", "filing_code": "123456"})
    assert "filing authorization code is required" in resp.text
    assert "You have no appeals" in c.get("/appeals").text


def test_filing_code_works_once_and_second_appeal_is_refused(client):
    c, _ = client
    login(c)
    code = c.post("/reviewer/grant", data={"key": "test-key", "claim_id": "CLM-20481"}).json()["filing_code"]
    data = {"letter": "x" * 80, "confirm": "yes", "filing_code": code}
    assert "Appeal received" in c.post("/claims/CLM-20481/appeal", data=data).text
    assert "already has an appeal" in c.post("/claims/CLM-20481/appeal", data=data).text
    paid = c.post("/claims/CLM-20377/appeal", data=data).text
    assert "already has an appeal or is not denied" in paid


def test_api_docs_are_not_public(client):
    c, _ = client
    assert c.get("/docs").status_code == 404 and c.get("/openapi.json").status_code == 404
