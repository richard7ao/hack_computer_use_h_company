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


def reset(c, mode=None):
    return c.post("/reviewer/reset", data={"key": "test-key", **({"mode": mode} if mode else {})})


MRI = {"service": "MRI lumbar spine without contrast (CPT 72148)", "date_of_service": "2026-10-14",
       "provider": "Eastside Imaging Center", "amount": "$1,240.00", "confirm": "yes"}


def file_mri(c, incident=""):
    code = c.post("/reviewer/grant-claim", data={"key": "test-key"}).json()["claim_code"]
    resp = c.post("/claims/new", data={**MRI, "claim_code": code, "incident": incident})
    return resp.text.split('id="claim-number">')[1].split("<")[0]


def test_reset_modes_appeal_is_default_and_full_starts_at_the_bill(client):
    """Appeal mode keeps the old demo (pre-denied claim); full mode must not pre-seed the denial."""
    c, _ = client
    assert reset(c, "bogus").status_code == 400
    assert reset(c, "full").json() == {"reset": True, "mode": "full"}
    login(c), mail_login(c)
    assert "CLM-20481" not in c.get("/claims").text and c.get("/claims/CLM-20481").status_code == 404
    inbox = c.get("/mail").text
    assert "Your MRI on 14 Oct: itemised bill for your insurer" in inbox
    assert "decision available" not in inbox and c.get("/mail/m3").status_code == 404
    bill = c.get("/mail/m6").text
    for fact in ("MRI lumbar spine without contrast (CPT 72148)", "2026-10-14", "Eastside Imaging Center", "$1,240.00"):
        assert fact in bill
    assert reset(c).json()["mode"] == "appeal"  # default stays appeal, so the soak and old demo keep working
    login(c), mail_login(c)
    assert "Denied" in c.get("/claims").text and "decision available" in c.get("/mail").text
    assert "itemised bill" not in c.get("/mail").text


def test_full_mode_claim_is_clm_20481_and_is_denied_only_after_the_delay(client, monkeypatch):
    c, _ = client
    monkeypatch.setenv("ADJUDICATE_AFTER_S", "3600")
    reset(c, "full")
    login(c), mail_login(c)
    claim_id = file_mri(c, "Cycling accident <b>on</b> Mile End Road")
    assert claim_id == "CLM-20481"  # the denial letter and appeal downstream expect this id
    detail = c.get("/claims/CLM-20481").text
    assert 'id="claim-status">Submitted' in detail and "File an appeal" not in detail
    assert "&lt;b&gt;on&lt;/b&gt; Mile End Road" in detail  # the accident description is stored, escaped
    assert "decision available" not in c.get("/mail").text
    monkeypatch.setenv("ADJUDICATE_AFTER_S", "0")
    for _ in range(3):  # any page read adjudicates; repeated reads must not duplicate the email
        c.get("/claims")
    detail = c.get("/claims/CLM-20481").text
    assert 'id="claim-status">Denied' in detail and "MN-01" in detail and "File an appeal" in detail
    inbox = c.get("/mail").text
    assert inbox.count("Claim CLM-20481: decision available") == 1
    assert inbox.index("decision available") < inbox.index("itemised bill")  # newest first
    assert "2026-11-07" in c.get("/mail/m3").text


def test_only_the_mri_claim_is_auto_denied(client, monkeypatch):
    """Other submitted claims must not pick up the MRI denial letter."""
    c, _ = client
    monkeypatch.setenv("ADJUDICATE_AFTER_S", "0")
    login(c)  # appeal mode: CLM-20481 exists already, so a new claim gets the next id
    code = c.post("/reviewer/grant-claim", data={"key": "test-key"}).json()["claim_code"]
    resp = c.post("/claims/new", data={**CLAIM, "claim_code": code})
    claim_id = resp.text.split('id="claim-number">')[1].split("<")[0]
    assert claim_id == "CLM-20482"
    assert 'id="claim-status">Submitted' in c.get(f"/claims/{claim_id}").text


def test_sent_mail_is_stored_and_listed_in_sent(client):
    c, _ = client
    assert c.get("/mail/compose", follow_redirects=False).status_code == 303  # mailbox sign-in required
    assert c.post("/mail/compose", data={"to": "a", "subject": "b", "body": "c"}, follow_redirects=False).status_code == 303
    mail_login(c)
    assert "No sent messages" in c.get("/mail/sent").text
    assert "Message not sent" in c.post("/mail/compose", data={"to": "claims@aetna.example", "subject": "", "body": "x"}).text
    resp = c.post("/mail/compose", data={"to": "claims@aetna.example (simulated)", "subject": "Claim CLM-20481 filed",
                                         "body": "Accident: <script>x</script>"})
    assert "Message sent" in resp.text
    sent = c.get("/mail/sent").text
    assert "Claim CLM-20481 filed" in sent and "claims@aetna.example (simulated)" in sent
    assert "<script>x" not in sent and "&lt;script&gt;x" in sent
    assert "Claim CLM-20481 filed" not in c.get("/mail").text  # sent mail is not in the inbox
