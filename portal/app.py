"""Simulated member portal for a demo claim with Aetna. Not affiliated with Aetna; no Aetna branding.

The H agent drives this site in its cloud browser, so pages are plain semantic HTML with visible
labels and one action per page. All data is synthetic.
"""

import html
import os
import secrets
import sqlite3
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse

DB_PATH = Path(os.environ.get("PORTAL_DB", Path(__file__).with_name("portal.db")))
UPLOAD_DIR = DB_PATH.with_name("uploads")
MEMBER_ID = "W448210533"
PASSWORD = os.environ["PORTAL_PASSWORD"]  # no defaults: the portal is public, refuse to start without secrets
REVIEWER_KEY = os.environ["REVIEWER_KEY"]
SESSION_COOKIE = "portal_session"
MAX_UPLOAD_BYTES = 5 * 1024 * 1024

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

app = FastAPI(title="Simulated member portal", docs_url=None, redoc_url=None, openapi_url=None)

BANNER = ("Simulated insurance portal for a hackathon demo. Not affiliated with or endorsed by Aetna. "
          "All data is synthetic.")


@app.middleware("http")
async def no_index(request: Request, call_next):  # type: ignore[no-untyped-def]
    response = await call_next(request)
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def reset_db() -> None:
    with db() as conn:
        conn.executescript(
            """
            DROP TABLE IF EXISTS claims; DROP TABLE IF EXISTS appeals; DROP TABLE IF EXISTS sessions;
            DROP TABLE IF EXISTS filing_codes;
            CREATE TABLE filing_codes (code TEXT PRIMARY KEY, claim_id TEXT, used INTEGER DEFAULT 0);
            CREATE TABLE claims (id TEXT PRIMARY KEY, date TEXT, service TEXT, amount TEXT, status TEXT);
            CREATE TABLE appeals (confirmation TEXT PRIMARY KEY, claim_id TEXT, letter TEXT,
                                  files TEXT, status TEXT, filed_at TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE sessions (token TEXT PRIMARY KEY);
            """
        )
        conn.executemany("INSERT INTO claims VALUES (?, ?, ?, ?, ?)", CLAIMS)


if not DB_PATH.exists():
    reset_db()


def page(title: str, body: str, logged_in: bool = True) -> HTMLResponse:
    nav = (
        '<nav><a href="/claims">My claims</a> | <a href="/appeals">My appeals</a> | '
        '<a href="/logout">Sign out</a></nav>'
        if logged_in
        else ""
    )
    return HTMLResponse(
        f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex, nofollow"><title>{html.escape(title)} - Member portal (simulation)</title>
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
</style></head><body><header>Member Portal (simulation)</header><div class="banner" role="note">{BANNER}</div>{nav}<main><h1>{html.escape(title)}</h1>{body}</main></body></html>"""
    )


def require_login(request: Request) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    with db() as conn:
        if not token or not conn.execute("SELECT 1 FROM sessions WHERE token=?", (token,)).fetchone():
            raise HTTPException(status_code=303, headers={"Location": "/"})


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
        f'<tr><td>{r["id"]}</td><td>{r["date"]}</td><td>{html.escape(r["service"])}</td><td>{r["amount"]}</td>'
        f'<td class="{"denied" if r["status"] == "Denied" else "ok"}">{r["status"]}</td>'
        f'<td><a href="/claims/{r["id"]}">View claim {r["id"]}</a></td></tr>'
        for r in rows
    )
    return page(
        "My claims",
        f"<table><tr><th>Claim</th><th>Date</th><th>Service</th><th>Billed</th><th>Status</th><th></th></tr>{trs}</table>",
    )


@app.get("/claims/{claim_id}", response_class=HTMLResponse)
def claim_detail(claim_id: str, request: Request) -> HTMLResponse:
    require_login(request)
    claim = claim_or_404(claim_id)
    body = f'<p>Service: {html.escape(claim["service"])}<br>Date: {claim["date"]}<br>Status: <b>{claim["status"]}</b></p>'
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
def reviewer_reset(key: str = Form(...)) -> dict:
    check_reviewer(key)
    reset_db()
    return {"reset": True}
