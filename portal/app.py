"""Simulated member portal for a demo claim with Aetna. Not affiliated with Aetna; no Aetna branding.

The H agent drives this site in its cloud browser, so pages are plain semantic HTML with visible
labels and one action per page. All data is synthetic.
"""

import html
import os
import secrets
import sqlite3
import time
from datetime import date
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse

DB_PATH = Path(os.environ.get("PORTAL_DB", Path(__file__).with_name("portal.db")))
UPLOAD_DIR = DB_PATH.with_name("uploads")
MEMBER_ID = "W448210533"
PASSWORD = os.environ["PORTAL_PASSWORD"]  # no defaults: the portal is public, refuse to start without secrets
REVIEWER_KEY = os.environ["REVIEWER_KEY"]
SESSION_COOKIE = "portal_session"
MAIL_ADDRESS = "jordan.ellis@mail.example"
MAIL_COOKIE = "mail_session"  # separate from the portal's: signing in to one never signs in to the other
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_INCIDENT = 2000
MAX_MAIL_BODY = 5000

DENIAL_LETTER = """SIMULATED NOTICE FOR A HACKATHON DEMO. SYNTHETIC DATA. NOT ISSUED BY AETNA.

NOTICE OF ADVERSE BENEFIT DETERMINATION

Member: Jordan Ellis    Member ID: W448210533    Plan: Aetna Choice POS II (simulated)
Claim: CLM-20481    Date of service: 2026-10-14
Service: MRI lumbar spine without contrast (CPT 72148)
Provider: Eastside Imaging Center

Decision: DENIED
Reason code: MN-01 Not medically necessary.
Explanation: We reviewed this request against Aetna Clinical Policy Bulletin 0236, "Magnetic Resonance Imaging
(MRI) and Computed Tomography (CT) of the Spine". Under that policy, MRI of the lumbar spine for low back pain is
considered medically necessary when, for example, there is persistent pain with radiculopathy and objective motor
or reflex findings after 6 weeks of conservative therapy, or a rapidly progressing neurological deficit. The
information submitted with this claim did not show that these criteria were met.

Your rights: You may request an internal appeal within 180 days of this notice. Include any medical records
that support your request. If we uphold this decision you may request an external review.
"""

CLAIMS = [
    ("CLM-20481", "2026-10-14", "MRI lumbar spine without contrast (CPT 72148)", "$1,240.00", "Denied"),
    ("CLM-20377", "2026-09-30", "Physical therapy session (CPT 97110)", "$95.00", "Paid"),
    ("CLM-20211", "2026-09-02", "Office visit, established patient (CPT 99214)", "$180.00", "Paid"),
]

# Synthetic mailbox. The insurer's email is the agent's starting point: it links to the denied claim in the portal.
EMAILS = [
    {"id": "m1", "sender": "Brightline Pharmacy", "subject": "Your prescription is ready for pickup",
     "date": "2026-11-05", "body": "<p>Hi Jordan,</p><p>Your prescription (naproxen 500 mg) is ready for pickup at "
     "Brightline Pharmacy, 14 Mill Road. We will hold it for 7 days.</p><p>Brightline Pharmacy</p>"},
    {"id": "m2", "sender": "Priya Shah (work)", "subject": "Notes from Tuesday's planning meeting",
     "date": "2026-11-04", "body": "<p>Hi Jordan,</p><p>Attached are the notes from Tuesday. Can you send your "
     "estimates for the Q1 roadmap by Friday?</p><p>Thanks,<br>Priya</p>"},
    {"id": "m3", "sender": "Aetna Member Services (simulated)",
     "subject": "Claim CLM-20481: decision available", "date": "2026-11-03",
     "body": "<p>Dear Jordan Ellis,</p><p>A decision is available for your claim CLM-20481 (date of service "
     "2026-10-14). The claim was not approved. You can read the full decision and your appeal rights in your "
     "member portal.</p><p><a class=\"btn\" href=\"/claims/CLM-20481\">View your claim decision</a></p>"
     "<p>This is a simulated email for a hackathon demo. Not sent by Aetna.</p>"},
    {"id": "m4", "sender": "City Runners Club", "subject": "November newsletter: winter training plan",
     "date": "2026-11-01", "body": "<p>This month: a gentle winter training plan, our Sunday 5k route, and "
     "stretching tips for lower back health.</p><p>City Runners Club</p>"},
    {"id": "m5", "sender": "Eastside Family Practice", "subject": "Appointment reminder: 2026-11-12, 9:30",
     "date": "2026-10-29", "body": "<p>This is a reminder of your follow-up appointment with Dr. A. Okafor on "
     "2026-11-12 at 9:30.</p><p>Eastside Family Practice</p>"},
    # The full flow starts here: the clinic's bill, which the agent turns into a claim.
    {"id": "m6", "sender": "Eastside Imaging Center", "subject": "Your MRI on 14 Oct: itemised bill for your insurer",
     "date": "2026-11-06", "body": "<p>Dear Jordan Ellis,</p><p>Please send this itemised bill to your insurer to "
     "claim for your scan.</p><table><tr><th>Service</th><td>MRI lumbar spine without contrast (CPT 72148)</td></tr>"
     "<tr><th>Date of service</th><td>2026-10-14</td></tr><tr><th>Provider</th><td>Eastside Imaging Center</td></tr>"
     "<tr><th>Amount billed</th><td>$1,240.00</td></tr></table><p>Eastside Imaging Center, billing department</p>"
     "<p>This is a simulated email for a hackathon demo.</p>"},
]
EMAIL_BY_ID = {m["id"]: m for m in EMAILS}
DENIAL_EMAIL = "m3"
BILL_EMAIL = "m6"
DENIED_CLAIM = "CLM-20481"  # the MRI claim: DENIAL_LETTER and DENIAL_EMAIL are about this claim only
FIRST_NEW_CLAIM = 20481  # after a full-mode reset the first claim filed is CLM-20481
FULL_DENIAL_EMAIL_DATE = "2026-11-07"  # in full mode the decision arrives after the bill (2026-11-06)
ORDINARY_MAIL = ("m1", "m2", "m4", "m5")
# Reset modes: 'appeal' starts at the denial (CLM-20481 already denied); 'full' starts at the clinic's bill.
MODES = {
    "appeal": (CLAIMS, [*ORDINARY_MAIL, DENIAL_EMAIL]),
    "full": ([c for c in CLAIMS if c[0] != DENIED_CLAIM], [*ORDINARY_MAIL, BILL_EMAIL]),
}


def adjudicate_after_s() -> float:
    return float(os.environ.get("ADJUDICATE_AFTER_S", "45"))

app = FastAPI(title="Simulated member portal", docs_url=None, redoc_url=None, openapi_url=None)

BANNER = ("Simulated insurance portal for a hackathon demo. Not affiliated with or endorsed by Aetna. "
          "All data is synthetic.")


@app.middleware("http")
async def no_index(request: Request, call_next):  # type: ignore[no-untyped-def]
    adjudicate()  # "when any page reads it": every request sees the insurer's latest decision
    response = await call_next(request)
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


# Tables added after the first demo DB was created: IF NOT EXISTS, so an existing portal.db gains them on startup.
NEWER_TABLES = """
CREATE TABLE IF NOT EXISTS mail_sessions (token TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS claim_codes (code TEXT PRIMARY KEY, used INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS inbox (id TEXT PRIMARY KEY, date TEXT);
CREATE TABLE IF NOT EXISTS claim_meta (claim_id TEXT PRIMARY KEY, submitted_at REAL, incident TEXT);
CREATE TABLE IF NOT EXISTS sent_mail (id INTEGER PRIMARY KEY AUTOINCREMENT, to_addr TEXT, subject TEXT, body TEXT,
                                      sent_at TEXT DEFAULT CURRENT_TIMESTAMP);
"""


def seed_inbox(conn: sqlite3.Connection, ids: list[str]) -> None:
    conn.executemany("INSERT OR IGNORE INTO inbox VALUES (?, ?)", [(i, EMAIL_BY_ID[i]["date"]) for i in ids])


def reset_db(mode: str = "appeal") -> None:
    claims_seed, mail_seed = MODES[mode]
    with db() as conn:
        conn.executescript(
            """
            DROP TABLE IF EXISTS claims; DROP TABLE IF EXISTS appeals; DROP TABLE IF EXISTS sessions;
            DROP TABLE IF EXISTS filing_codes; DROP TABLE IF EXISTS mail_sessions; DROP TABLE IF EXISTS claim_codes;
            DROP TABLE IF EXISTS inbox; DROP TABLE IF EXISTS claim_meta; DROP TABLE IF EXISTS sent_mail;
            CREATE TABLE filing_codes (code TEXT PRIMARY KEY, claim_id TEXT, used INTEGER DEFAULT 0);
            CREATE TABLE claims (id TEXT PRIMARY KEY, date TEXT, service TEXT, amount TEXT, status TEXT);
            CREATE TABLE appeals (confirmation TEXT PRIMARY KEY, claim_id TEXT, letter TEXT,
                                  files TEXT, status TEXT, filed_at TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE sessions (token TEXT PRIMARY KEY);
            """
        )
        conn.executescript(NEWER_TABLES)
        conn.executemany("INSERT INTO claims VALUES (?, ?, ?, ?, ?)", claims_seed)
        seed_inbox(conn, mail_seed)


if not DB_PATH.exists():
    reset_db()
with db() as _conn:
    _conn.executescript(NEWER_TABLES)
    if not _conn.execute("SELECT 1 FROM inbox").fetchone():  # a demo DB from before the inbox table: appeal mode
        seed_inbox(_conn, MODES["appeal"][1])


def adjudicate() -> None:
    """Simulated insurer: a submitted MRI claim is denied once it is old enough, and the decision email arrives.

    The UPDATE's rowcount makes this happen exactly once, however many requests race here."""
    cutoff = time.time() - adjudicate_after_s()
    with db() as conn:
        denied = conn.execute(
            "UPDATE claims SET status='Denied' WHERE id=? AND status='Submitted' AND id IN "
            "(SELECT claim_id FROM claim_meta WHERE submitted_at <= ?)", (DENIED_CLAIM, cutoff)).rowcount
        if denied:
            conn.execute("INSERT OR IGNORE INTO inbox VALUES (?, ?)", (DENIAL_EMAIL, FULL_DENIAL_EMAIL_DATE))


PORTAL_NAV = ('<nav><a href="/claims">My claims</a> | <a href="/appeals">My appeals</a> | '
              '<a href="/claims/new">Submit a claim</a> | <a href="/logout">Sign out</a></nav>')
MAIL_NAV = ('<nav><a href="/mail">Inbox</a> | <a href="/mail/compose">Compose</a> | <a href="/mail/sent">Sent</a> | '
            '<a href="/mail/logout">Sign out</a></nav>')


def page(title: str, body: str, logged_in: bool = True, site: str = "Member portal", nav: str = PORTAL_NAV) -> HTMLResponse:
    nav = nav if logged_in else ""
    return HTMLResponse(
        f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex, nofollow"><title>{html.escape(title)} - {site} (simulation)</title>
<style>
body{{font-family:system-ui,sans-serif;max-width:860px;margin:0 auto;padding:16px;background:#f6f7f4;color:#1d2a1f}}
.banner{{background:#fff4d6;border:1px solid #e0c46c;padding:8px 12px;font-size:14px;margin-top:8px}}
header{{background:#33413a;color:#fff;padding:14px 18px;font-size:22px;font-weight:600}}
nav{{margin:12px 0;font-size:17px}} a{{color:#235a8c}}
table{{width:100%;border-collapse:collapse;background:#fff}} th,td{{border:1px solid #ccd;padding:10px;text-align:left}}
.btn{{display:inline-block;background:#235a8c;color:#fff;padding:12px 22px;border:0;font-size:17px;border-radius:4px;text-decoration:none;cursor:pointer}}
pre{{white-space:pre-wrap;background:#fff;border:1px solid #ccd;padding:14px}}
label{{display:block;margin-top:14px;font-weight:600}} input,textarea{{font-size:16px;padding:8px;width:100%;box-sizing:border-box}}
.denied{{color:#a32020;font-weight:700}} .ok{{color:#1f7a35;font-weight:700}}
</style></head><body><header>{site} (simulation)</header><div class="banner" role="note">{BANNER}</div>{nav}<main><h1>{html.escape(title)}</h1>{body}</main></body></html>"""
    )


def require_login(request: Request) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    with db() as conn:
        if not token or not conn.execute("SELECT 1 FROM sessions WHERE token=?", (token,)).fetchone():
            raise HTTPException(status_code=303, headers={"Location": "/"})


def mail_page(title: str, body: str, logged_in: bool = True) -> HTMLResponse:
    return page(title, body, logged_in, site="Mail", nav=MAIL_NAV)


def require_mail_login(request: Request) -> None:
    token = request.cookies.get(MAIL_COOKIE)
    with db() as conn:
        if not token or not conn.execute("SELECT 1 FROM mail_sessions WHERE token=?", (token,)).fetchone():
            raise HTTPException(status_code=303, headers={"Location": "/mail/login"})


def claim_or_404(claim_id: str) -> sqlite3.Row:
    with db() as conn:
        row = conn.execute("SELECT * FROM claims WHERE id=?", (claim_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Claim not found")
    return row


@app.get("/", response_class=HTMLResponse)
def login_form(error: str = "") -> HTMLResponse:
    msg = '<p class="denied">Member ID or password is incorrect.</p>' if error else ""
    return page(
        "Sign in",
        f"""{msg}<form method="post" action="/login">
<label for="member_id">Member ID</label><input id="member_id" name="member_id" autocomplete="username">
<label for="password">Password</label><input id="password" name="password" type="password" autocomplete="current-password">
<p><button class="btn" type="submit">Sign in</button></p></form>""",
        logged_in=False,
    )


@app.post("/login")
def login(member_id: str = Form(...), password: str = Form(...)) -> RedirectResponse:
    if member_id.strip() != MEMBER_ID or password != PASSWORD:
        return RedirectResponse("/?error=1", status_code=303)
    token = secrets.token_urlsafe(24)
    with db() as conn:
        conn.execute("INSERT INTO sessions VALUES (?)", (token,))
    resp = RedirectResponse("/claims", status_code=303)
    resp.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", secure=True)
    return resp


@app.get("/logout")
def logout(request: Request) -> RedirectResponse:
    with db() as conn:
        conn.execute("DELETE FROM sessions WHERE token=?", (request.cookies.get(SESSION_COOKIE, ""),))
    resp = RedirectResponse("/", status_code=303)
    resp.delete_cookie(SESSION_COOKIE)
    return resp


@app.get("/claims", response_class=HTMLResponse)
def claims(request: Request) -> HTMLResponse:
    require_login(request)
    with db() as conn:
        rows = conn.execute("SELECT * FROM claims ORDER BY date DESC").fetchall()
    trs = "".join(
        f'<tr><td>{r["id"]}</td><td>{html.escape(r["date"])}</td><td>{html.escape(r["service"])}</td>'
        f'<td>{html.escape(r["amount"])}</td>'
        f'<td class="{"denied" if r["status"] == "Denied" else "ok"}">{r["status"]}</td>'
        f'<td><a href="/claims/{r["id"]}">View claim {r["id"]}</a></td></tr>'
        for r in rows
    )
    return page(
        "My claims",
        f"<table><tr><th>Claim</th><th>Date</th><th>Service</th><th>Billed</th><th>Status</th><th></th></tr>{trs}</table>",
    )


@app.get("/claims/new", response_class=HTMLResponse)  # declared before /claims/{claim_id} so "new" is not a claim id
def new_claim_form(request: Request) -> HTMLResponse:
    require_login(request)
    return page(
        "Submit a claim",
        """<form method="post" action="/claims/new">
<label for="service">Service description</label><input id="service" name="service">
<label for="date_of_service">Date of service (YYYY-MM-DD)</label><input id="date_of_service" name="date_of_service" placeholder="YYYY-MM-DD">
<label for="provider">Provider name</label><input id="provider" name="provider">
<label for="amount">Amount billed</label><input id="amount" name="amount" placeholder="$0.00">
<label for="incident">Accident / incident details (optional)</label><textarea id="incident" name="incident" rows="4"></textarea>
<label for="claim_code">Claim authorization code</label><input id="claim_code" name="claim_code" autocomplete="off">
<label><input type="checkbox" name="confirm" value="yes" style="width:auto"> I confirm this claim is accurate</label>
<p><button class="btn" type="submit">Submit claim</button></p></form>""",
    )


def iso_date(value: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return ""


@app.post("/claims/new", response_class=HTMLResponse)
def submit_claim(
    request: Request,
    service: str = Form(""),
    date_of_service: str = Form(""),
    provider: str = Form(""),
    amount: str = Form(""),
    claim_code: str = Form(""),
    confirm: str = Form(""),
    incident: str = Form(""),
) -> HTMLResponse:
    require_login(request)
    svc, prov, amt, inc = service.strip(), provider.strip(), amount.strip(), incident.strip()
    dos = iso_date(date_of_service.strip())
    fields = (svc, dos, prov, amt)
    if not all(fields) or any(len(f) > 200 for f in fields) or len(inc) > MAX_INCIDENT or confirm != "yes":
        return page("Claim not submitted", '<p class="denied">Please fill in every field (date as YYYY-MM-DD) and tick '
                    'the confirmation box.</p><p><a href="/claims/new">Back to the claim form</a></p>')
    with db() as conn:  # one-time code issued only after the customer approves the claim in Overturn
        used = conn.execute("UPDATE claim_codes SET used=1 WHERE code=? AND used=0", (claim_code.strip(),)).rowcount
    if not used:
        return page("Claim not submitted", '<p class="denied">A valid claim authorization code is required.</p>')
    with db() as conn:  # deterministic: after a full-mode reset the MRI claim is CLM-20481, as the denial expects
        top = conn.execute("SELECT MAX(CAST(SUBSTR(id, 5) AS INTEGER)) FROM claims").fetchone()[0] or 0
        claim_id = f"CLM-{max(FIRST_NEW_CLAIM, top + 1)}"
        # shortcut: the claims table has no provider column, so it is kept in the service text; add a column if needed
        conn.execute("INSERT INTO claims VALUES (?, ?, ?, ?, ?)", (claim_id, dos, f"{svc}, {prov}", amt, "Submitted"))
        conn.execute("INSERT INTO claim_meta VALUES (?, ?, ?)", (claim_id, time.time(), inc))
    return page(
        "Claim submitted",
        f'<p class="ok">Your claim has been submitted.</p><p>Claim number: <b id="claim-number">{claim_id}</b></p>'
        f"<p>Service: {html.escape(svc)}<br>Provider: {html.escape(prov)}<br>Status: Submitted</p>"
        + (f"<h2>Accident / incident details</h2><pre>{html.escape(inc)}</pre>" if inc else ""),
    )


@app.get("/claims/{claim_id}", response_class=HTMLResponse)
def claim_detail(claim_id: str, request: Request) -> HTMLResponse:
    require_login(request)
    claim = claim_or_404(claim_id)
    body = (f'<p>Service: {html.escape(claim["service"])}<br>Date: {html.escape(claim["date"])}<br>'
            f'Billed: {html.escape(claim["amount"])}<br>Status: <b id="claim-status">{claim["status"]}</b></p>')
    with db() as conn:
        meta = conn.execute("SELECT incident FROM claim_meta WHERE claim_id=?", (claim_id,)).fetchone()
    if meta and meta["incident"]:
        body += f'<h2>Accident / incident details</h2><pre>{html.escape(meta["incident"])}</pre>'
    if claim["status"] == "Denied":
        body += (
            f"<h2>Denial letter</h2><pre>{html.escape(DENIAL_LETTER)}</pre>"
            f'<p><a href="/claims/{claim_id}/letter.txt">Download denial letter</a></p>'
            f'<p><a class="btn" href="/claims/{claim_id}/appeal">File an appeal</a></p>'
        )
    return page(f"Claim {claim_id}", body)


@app.get("/claims/{claim_id}/letter.txt", response_class=PlainTextResponse)
def denial_letter(claim_id: str, request: Request) -> PlainTextResponse:
    require_login(request)
    if claim_or_404(claim_id)["status"] != "Denied":
        raise HTTPException(404, "No denial letter for this claim")
    return PlainTextResponse(DENIAL_LETTER)


@app.get("/claims/{claim_id}/appeal", response_class=HTMLResponse)
def appeal_form(claim_id: str, request: Request) -> HTMLResponse:
    require_login(request)
    claim_or_404(claim_id)
    return page(
        f"File an appeal for claim {claim_id}",
        f"""<form method="post" action="/claims/{claim_id}/appeal" enctype="multipart/form-data">
<label for="filing_code">Filing authorization code</label><input id="filing_code" name="filing_code" autocomplete="off">
<label for="letter">Appeal letter</label><textarea id="letter" name="letter" rows="14"></textarea>
<label for="documents">Supporting documents (optional)</label><input id="documents" name="documents" type="file" multiple>
<label><input type="checkbox" name="confirm" value="yes" style="width:auto"> I confirm this appeal is accurate</label>
<p><button class="btn" type="submit">Submit appeal</button></p></form>""",
    )


@app.post("/claims/{claim_id}/appeal", response_class=HTMLResponse)
async def submit_appeal(
    claim_id: str,
    request: Request,
    letter: str = Form(""),
    confirm: str = Form(""),
    filing_code: str = Form(""),
    documents: list[UploadFile] = File(default=[]),
) -> HTMLResponse:
    require_login(request)
    claim = claim_or_404(claim_id)
    with db() as conn:
        open_appeal = conn.execute("SELECT 1 FROM appeals WHERE claim_id=?", (claim_id,)).fetchone()
    if claim["status"] != "Denied" or open_appeal:
        return page("Appeal not submitted", '<p class="denied">This claim already has an appeal or is not denied.</p>')
    if len(letter.strip()) < 50 or confirm != "yes":
        return page("Appeal not submitted", '<p class="denied">Please write your appeal letter and tick the confirmation box.</p>'
                    f'<p><a href="/claims/{claim_id}/appeal">Back to the appeal form</a></p>')
    with db() as conn:  # one-time code issued only after the customer approves; read/status agents never get one
        used = conn.execute("UPDATE filing_codes SET used=1 WHERE code=? AND claim_id=? AND used=0",
                            (filing_code.strip(), claim_id)).rowcount
    if not used:
        return page("Appeal not submitted", '<p class="denied">A valid filing authorization code is required.</p>')
    UPLOAD_DIR.mkdir(exist_ok=True)
    names = []
    for doc in documents:
        if doc.filename:
            data = await doc.read(MAX_UPLOAD_BYTES + 1)
            if len(data) > MAX_UPLOAD_BYTES:
                raise HTTPException(413, "File too large")
            safe = Path(doc.filename).name
            (UPLOAD_DIR / f"{secrets.token_hex(4)}-{safe}").write_bytes(data)
            names.append(safe)
    confirmation = f"APL-{secrets.randbelow(900000) + 100000}"
    with db() as conn:
        conn.execute(
            "INSERT INTO appeals (confirmation, claim_id, letter, files, status) VALUES (?, ?, ?, ?, ?)",
            (confirmation, claim_id, letter, ", ".join(names), "Under review"),
        )
    return page(
        "Appeal received",
        f'<p class="ok">Your appeal has been received.</p><p>Confirmation number: <b id="confirmation">{confirmation}</b></p>'
        f"<p>Claim: {claim_id}<br>Status: Under review</p>",
    )


@app.get("/appeals", response_class=HTMLResponse)
def appeals(request: Request) -> HTMLResponse:
    require_login(request)
    with db() as conn:
        rows = conn.execute("SELECT * FROM appeals ORDER BY filed_at DESC").fetchall()
    if not rows:
        return page("My appeals", "<p>You have no appeals.</p>")
    trs = "".join(
        f'<tr><td>{r["confirmation"]}</td><td>{r["claim_id"]}</td><td>{r["filed_at"]}</td>'
        f'<td class="{"ok" if r["status"].startswith("Overturned") else ""}">{r["status"]}</td></tr>'
        for r in rows
    )
    return page("My appeals", f"<table><tr><th>Confirmation</th><th>Claim</th><th>Filed</th><th>Status</th></tr>{trs}</table>")


@app.get("/mail/login", response_class=HTMLResponse)
def mail_login_form(error: str = "") -> HTMLResponse:
    msg = '<p class="denied">Email address or password is incorrect.</p>' if error else ""
    return mail_page(
        "Sign in to your mailbox",
        f"""{msg}<form method="post" action="/mail/login">
<label for="address">Email address</label><input id="address" name="address" autocomplete="username">
<label for="password">Password</label><input id="password" name="password" type="password" autocomplete="current-password">
<p><button class="btn" type="submit">Sign in</button></p></form>""",
        logged_in=False,
    )


@app.post("/mail/login")
def mail_login(address: str = Form(...), password: str = Form(...)) -> RedirectResponse:
    if address.strip().lower() != MAIL_ADDRESS or password != PASSWORD:
        return RedirectResponse("/mail/login?error=1", status_code=303)
    token = secrets.token_urlsafe(24)
    with db() as conn:
        conn.execute("INSERT INTO mail_sessions VALUES (?)", (token,))
    resp = RedirectResponse("/mail", status_code=303)
    resp.set_cookie(MAIL_COOKIE, token, httponly=True, samesite="lax", secure=True)
    return resp


@app.get("/mail/logout")
def mail_logout(request: Request) -> RedirectResponse:
    with db() as conn:
        conn.execute("DELETE FROM mail_sessions WHERE token=?", (request.cookies.get(MAIL_COOKIE, ""),))
    resp = RedirectResponse("/mail/login", status_code=303)
    resp.delete_cookie(MAIL_COOKIE)
    return resp


@app.get("/mail", response_class=HTMLResponse)
def inbox(request: Request) -> HTMLResponse:
    require_mail_login(request)
    with db() as conn:  # newest first, so the later denial email sits above the clinic's bill
        rows = conn.execute("SELECT id, date FROM inbox ORDER BY date DESC, rowid DESC").fetchall()
    trs = "".join(
        f'<tr><td>{html.escape(EMAIL_BY_ID[r["id"]]["sender"])}</td><td><a href="/mail/{r["id"]}">'
        f'{html.escape(EMAIL_BY_ID[r["id"]]["subject"])}</a></td><td>{r["date"]}</td></tr>'
        for r in rows
    )
    return mail_page("Inbox", f"<table><tr><th>From</th><th>Subject</th><th>Received</th></tr>{trs}</table>")


# /mail/compose and /mail/sent are declared before /mail/{message_id} so they are not message ids
@app.get("/mail/compose", response_class=HTMLResponse)
def compose_form(request: Request) -> HTMLResponse:
    require_mail_login(request)
    return mail_page(
        "New message",
        """<form method="post" action="/mail/compose">
<label for="to">To</label><input id="to" name="to" autocomplete="off">
<label for="subject">Subject</label><input id="subject" name="subject" autocomplete="off">
<label for="body">Message</label><textarea id="body" name="body" rows="10"></textarea>
<p><button class="btn" type="submit">Send</button></p></form>""",
    )


@app.post("/mail/compose", response_class=HTMLResponse)
def send_email(request: Request, to: str = Form(""), subject: str = Form(""), body: str = Form("")) -> HTMLResponse:
    """Simulated: nothing leaves this server. The message is stored and listed in Sent."""
    require_mail_login(request)
    to, subject, body = to.strip(), subject.strip(), body.strip()
    if not (to and subject and body) or len(to) > 200 or len(subject) > 200 or len(body) > MAX_MAIL_BODY:
        return mail_page("Message not sent", '<p class="denied">Please fill in To, Subject and Message.</p>'
                         '<p><a href="/mail/compose">Back to the message</a></p>')
    with db() as conn:
        conn.execute("INSERT INTO sent_mail (to_addr, subject, body) VALUES (?, ?, ?)", (to, subject, body))
    return mail_page("Message sent", f'<p class="ok">Your message was sent.</p><p>To: {html.escape(to)}<br>'
                     f'Subject: <b id="sent-subject">{html.escape(subject)}</b></p><p><a href="/mail/sent">Sent</a></p>')


@app.get("/mail/sent", response_class=HTMLResponse)
def sent_folder(request: Request) -> HTMLResponse:
    require_mail_login(request)
    with db() as conn:
        rows = conn.execute("SELECT * FROM sent_mail ORDER BY id DESC").fetchall()
    if not rows:
        return mail_page("Sent", "<p>No sent messages.</p>")
    items = "".join(
        f'<article><h2>{html.escape(r["subject"])}</h2><p>To: {html.escape(r["to_addr"])}<br>Sent: {r["sent_at"]}</p>'
        f'<pre>{html.escape(r["body"])}</pre></article>'
        for r in rows
    )
    return mail_page("Sent", items)


@app.get("/mail/{message_id}", response_class=HTMLResponse)
def read_email(message_id: str, request: Request) -> HTMLResponse:
    require_mail_login(request)
    with db() as conn:
        row = conn.execute("SELECT date FROM inbox WHERE id=?", (message_id,)).fetchone()
    if not row:  # only mail that has arrived: the denial email does not exist before the claim is decided
        raise HTTPException(404, "Message not found")
    msg = EMAIL_BY_ID[message_id]
    head = f'<p>From: <b>{html.escape(msg["sender"])}</b><br>To: {MAIL_ADDRESS}<br>Received: {row["date"]}</p>'
    return mail_page(msg["subject"], f'{head}<article>{msg["body"]}</article><p><a href="/mail">Back to inbox</a></p>')


def check_reviewer(key: str) -> None:
    if not secrets.compare_digest(key, REVIEWER_KEY):
        raise HTTPException(403, "Forbidden")


@app.post("/reviewer/decide")
def reviewer_decide(key: str = Form(...), confirmation: str = Form(...)) -> dict:
    """Demo-only: plays the insurer's reviewer overturning the denial."""
    check_reviewer(key)
    with db() as conn:
        appeal = conn.execute("SELECT claim_id FROM appeals WHERE confirmation=?", (confirmation,)).fetchone()
        if not appeal:
            raise HTTPException(404, "Appeal not found")
        conn.execute("UPDATE appeals SET status='Overturned - claim approved' WHERE confirmation=?", (confirmation,))
        conn.execute("UPDATE claims SET status='Approved on appeal' WHERE id=?", (appeal["claim_id"],))
    return {"confirmation": confirmation, "status": "Overturned - claim approved"}


@app.post("/reviewer/grant")
def reviewer_grant(key: str = Form(...), claim_id: str = Form(...)) -> dict:
    """Operator-only: issues the one-time filing code after the customer approves in Overturn."""
    check_reviewer(key)
    claim_or_404(claim_id)
    code = f"{secrets.randbelow(900000) + 100000}"
    with db() as conn:
        conn.execute("INSERT INTO filing_codes (code, claim_id) VALUES (?, ?)", (code, claim_id))
    return {"filing_code": code}


@app.post("/reviewer/grant-claim")
def reviewer_grant_claim(key: str = Form(...)) -> dict:
    """Operator-only: issues the one-time claim code after the customer approves a new claim in Overturn."""
    check_reviewer(key)
    code = f"{secrets.randbelow(900000) + 100000}"
    with db() as conn:
        conn.execute("INSERT INTO claim_codes (code) VALUES (?)", (code,))
    return {"claim_code": code}


@app.post("/reviewer/appeal")
def reviewer_appeal(key: str = Form(...), confirmation: str = Form(...)) -> dict:
    """Operator-only: the stored letter, so Overturn can verify it matches what the customer approved."""
    check_reviewer(key)
    with db() as conn:
        row = conn.execute("SELECT claim_id, letter FROM appeals WHERE confirmation=?", (confirmation,)).fetchone()
    if not row:
        raise HTTPException(404, "Appeal not found")
    return {"claim_id": row["claim_id"], "letter": row["letter"]}


@app.post("/reviewer/reset")
def reviewer_reset(key: str = Form(...), mode: str = Form("appeal")) -> dict:
    """mode=appeal: CLM-20481 already denied, denial email in the inbox. mode=full: starts at the clinic's bill."""
    check_reviewer(key)
    if mode not in MODES:
        raise HTTPException(400, f"mode must be one of {sorted(MODES)}")
    reset_db(mode)
    return {"reset": True, "mode": mode}
