"""The H agent depends on this flow: sign in, read the denial, file an appeal, see it overturned."""

import importlib
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture
def client(tmp_path):
    os.environ["PORTAL_DB"] = str(tmp_path / "portal.db")
    import portal.app as portal_app

    importlib.reload(portal_app)
    return TestClient(portal_app.app), portal_app


def login(c, password="demo-pass-2026"):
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
    resp = c.post("/claims/CLM-20481/appeal", data={"letter": letter, "confirm": "yes"},
                  files=[("documents", ("record.txt", b"8 weeks PT", "text/plain"))])
    assert "Appeal received" in resp.text
    confirmation = resp.text.split('id="confirmation">')[1].split("<")[0]
    assert "Under review" in c.get("/appeals").text

    assert c.post("/reviewer/decide", data={"key": "wrong", "confirmation": confirmation}).status_code == 403
    assert c.post("/reviewer/decide", data={"key": "reviewer-demo", "confirmation": confirmation}).status_code == 200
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
