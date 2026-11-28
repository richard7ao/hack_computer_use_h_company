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


def mail_login(c, password="test-pass"):
    return c.post("/mail/login", data={"address": "jordan.ellis@mail.example", "password": password},
                  follow_redirects=False)


def test_mailbox_has_its_own_sign_in(client):
    """The agent starts in the mailbox; a portal session must not open it, nor a wrong password."""
    c, _ = client
    assert c.get("/mail", follow_redirects=False).headers["location"] == "/mail/login"
    login(c)
    assert c.get("/mail", follow_redirects=False).status_code == 303
    assert mail_login(c, "nope").headers["location"] == "/mail/login?error=1"
    assert mail_login(c).headers["location"] == "/mail"
    resp = c.get("/mail")
    assert resp.status_code == 200 and "Mail (simulation)" in resp.text
    assert "Not affiliated with or endorsed by Aetna" in c.get("/mail/login").text


def test_inbox_lists_the_insurer_email_that_links_to_the_denied_claim(client):
    c, _ = client
    mail_login(c)
    inbox = c.get("/mail").text
    assert "Claim CLM-20481: decision available" in inbox and "Aetna Member Services (simulated)" in inbox
    assert inbox.count('href="/mail/m') >= 5  # the insurer's email sits among ordinary mail
    href = inbox.split("Claim CLM-20481: decision available")[0].rsplit('href="', 1)[1].split('"')[0]
    email = c.get(href).text
    assert "not approved" in email and "2026-11-03" in email
    assert '<a class="btn" href="/claims/CLM-20481">View your claim decision</a>' in email
    assert c.get("/mail/nope").status_code == 404


CLAIM = {"service": "Physical therapy session (CPT 97110)", "date_of_service": "2026-11-20",
         "provider": "Eastside Physical Therapy", "amount": "$95.00", "confirm": "yes"}


def test_new_claim_without_a_valid_code_is_refused(client):
    """Only the approved claim step gets a code, so no other agent session can send a claim."""
    c, _ = client
    login(c)
    assert "Claim authorization code" in c.get("/claims/new").text
    for code in ("", "123456"):
        resp = c.post("/claims/new", data={**CLAIM, "claim_code": code})
        assert "A valid claim authorization code is required" in resp.text and "claim-number" not in resp.text
    assert "Submitted" not in c.get("/claims").text
    assert c.post("/reviewer/grant-claim", data={"key": "wrong"}).status_code == 403


def test_new_claim_code_works_once(client):
    c, _ = client
    login(c)
    code = c.post("/reviewer/grant-claim", data={"key": "test-key"}).json()["claim_code"]
    bad_date = c.post("/claims/new", data={**CLAIM, "date_of_service": "20/11/2026", "claim_code": code}).text
    assert "Claim not submitted" in bad_date  # a form error does not burn the code
    resp = c.post("/claims/new", data={**CLAIM, "service": "<script>x</script>", "claim_code": code})
    assert "Claim submitted" in resp.text
    claim_id = resp.text.split('id="claim-number">')[1].split("<")[0]
    assert claim_id.startswith("CLM-") and len(claim_id) == 9
    listing = c.get("/claims").text
    assert claim_id in listing and "Submitted" in listing
    assert "<script>x" not in listing and "&lt;script&gt;x" in listing
    again = c.post("/claims/new", data={**CLAIM, "claim_code": code}).text
    assert "A valid claim authorization code is required" in again
