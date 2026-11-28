"""Overturn pipeline steps. Each computer-use step is one H Agents API session with a typed answer."""

import hashlib
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlparse

from hai_agents import Client
from pydantic import BaseModel, Field

AGENT = os.environ.get("H_AGENT", "h/web-surfer-pro")
DONE_STATUSES = {"completed", "idle"}  # sessions go idle after answering when kept interactive

OnStart = Callable[[str, str], None]  # (session_id, live_view_url)


class DenialFacts(BaseModel):
    email_subject: str = Field(description="Subject line of the insurer's email in the mailbox that led to the claim")
    claim_id: str
    member_name: str
    plan: str = Field(description="Plan name only, e.g. 'Aetna Choice POS II (simulated)'; no provider or other fields")
    service: str
    cpt_code: str
    date_of_service: str
    reason_code: str
    denial_reason: str = Field(description="The insurer's explanation, verbatim or close to it")
    criteria_cited: str = Field(description="The coverage criteria the denial says were not documented")
    policy_cited: str = Field(description="The insurer clinical policy the denial cites, by name and number")
    appeal_deadline_days: int


class Criterion(BaseModel):
    text: str = Field(description="One coverage criterion, as written in the source, without list connectors "
                                   "like 'or'/'and' or footnote markers")


class CoverageCriteria(BaseModel):
    source_title: str = Field(description="The policy's own title and number, not the browser tab title")
    source_url: str
    criteria: list[Criterion]


class AppealRules(BaseModel):
    source_title: str = Field(description="The page's own title")
    source_url: str
    how_to_submit: str = Field(description="How members submit an appeal (online, mail, fax), in one or two sentences")
    deadline_days: int = Field(description="Days a member has to file an appeal after the denial")
    external_review: str = Field(description="One sentence on the right to an independent external review")


class AppealConfirmation(BaseModel):
    confirmation_number: str
    status: str


class AppealStatus(BaseModel):
    confirmation_number: str
    status: Literal["Under review", "Overturned - claim approved", "Upheld - claim denied", "Not found"] = Field(
        description="The status exactly as the portal shows it, mapped to one of these values")


class ClaimDetails(BaseModel):
    """A new claim: typed by the customer or read from the clinic's bill, then approved as-is."""

    service: str = Field(min_length=1, max_length=200, description="The billed service with its CPT code, as on the bill")
    date_of_service: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="YYYY-MM-DD")
    provider: str = Field(min_length=1, max_length=200)
    amount: str = Field(pattern=r"^\$\d{1,3}(,\d{3})*(\.\d{2})?$", description="Amount billed, e.g. '$1,240.00'")
    incident: str = Field(default="", max_length=1000, description="Leave empty: the customer writes this")


class ClaimStatus(BaseModel):
    claim_number: str
    status: Literal["Submitted", "Processing", "Denied", "Approved", "Not found"] = Field(
        description="The claim's status exactly as the portal shows it, mapped to one of these values")


class EmailSent(BaseModel):
    subject: str = Field(description="The subject line of the message as sent")


class ClaimSubmission(BaseModel):
    claim_number: str
    status: str


@dataclass(frozen=True)
class Approval:
    """Issued only by the customer's Approve click; binds the approval to the exact letter or claim details."""

    digest: str


CLAIM_ID = re.compile(r"CLM-\d{3,10}")
CONFIRMATION = re.compile(r"APL-\d{3,10}")
FILING_CODE = re.compile(r"\d{6}")


def checked(value: str, pattern: re.Pattern[str]) -> str:
    """IDs come from model output; validate before they go into another agent's prompt."""
    if not pattern.fullmatch(value):
        raise ValueError(f"Unexpected id format: {value!r}")
    return value


def approval_digest(claim_id: str, letter: str) -> str:
    return hashlib.sha256(f"{claim_id}\n{letter}".encode()).hexdigest()


def approve(claim_id: str, letter: str) -> Approval:
    return Approval(approval_digest(checked(claim_id, CLAIM_ID), letter))


NEW_CLAIM = "new-claim"  # digest scope for new claims, so an appeal approval can never pass for a claim approval


def claim_text(details: ClaimDetails) -> str:
    """Canonical text of the claim the customer approved; any field changed afterwards changes the digest."""
    return "\n".join((details.service, details.date_of_service, details.provider, details.amount, details.incident))


def approve_claim(details: ClaimDetails) -> Approval:
    return Approval(approval_digest(NEW_CLAIM, claim_text(details)))


POLICY_HOSTS = ("aetna.com",)  # the insurer in the demo scenario; criteria from any other site are refused


def policy_source_ok(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and any(host == h or host.endswith("." + h) for h in POLICY_HOSTS)


def strip_tags(text: str) -> str:
    """Web and model text must not close the <letter> or <message> block in a prompt."""
    # angle brackets never survive, so no nesting trick can rebuild a closing tag
    return text.replace("<", "(").replace(">", ")")


def portal_url() -> str:
    return os.environ["PORTAL_URL"].rstrip("/")


def portal_login_text() -> str:
    return (
        f"Go to {portal_url()} and sign in with Member ID W448210533 and password "
        f"{os.environ['PORTAL_PASSWORD']}."
    )


def run_step[T: BaseModel](task: str, schema: type[T], on_start: OnStart | None = None, max_steps: int = 40) -> T:
    client = Client()
    handle = client.start_session(agent=AGENT, messages=task, answer_schema=schema, max_steps=max_steps)
    if on_start:
        session = handle.get()
        view = getattr(session, "agent_view_url", None) or f"https://platform.hcompany.ai/agents/sessions/{handle.id}"
        on_start(handle.id, view)
    result = handle.wait_for_completion(timeout_seconds=600)
    if result.status not in DONE_STATUSES or not isinstance(result.answer, schema):
        raise RuntimeError(f"H session {handle.id} ended {result.status}: {result.error or result.answer!r}")
    return result.answer


def read_denial(on_start: OnStart | None = None) -> DenialFacts:
    task = (
        f"Go to {portal_url()}/mail and sign in to the mailbox with email address jordan.ellis@mail.example and "
        f"password {os.environ['PORTAL_PASSWORD']}. In the inbox, find the email from the insurer about a claim "
        "decision, open it and note its subject. Click its link to view the claim decision. When the member "
        "portal asks you to sign in, use Member ID W448210533 and the same password; if you land on My claims "
        "after signing in, open the claim the email was about. Read the full denial letter. Report the email's "
        "subject and the facts from the denial letter. Do not file an appeal or change anything."
    )
    return run_step(task, DenialFacts, on_start)


def find_criteria(facts: DenialFacts, on_start: OnStart | None = None) -> CoverageCriteria:
    task = (
        f"A health insurer denied '{facts.service}' (CPT {facts.cpt_code}) as not medically necessary, citing "
        f"its policy: {facts.policy_cited}. Find that exact policy on the insurer's own public website, open it, "
        "and list every criterion under which MRI of the lumbar spine is considered medically necessary, as "
        "written. Return the page title and its exact URL. Read only: do not sign in or submit anything."
    )
    criteria = run_step(task, CoverageCriteria, on_start, max_steps=50)
    if not policy_source_ok(criteria.source_url):
        raise ValueError(f"Criteria came from {criteria.source_url!r}, not the insurer's own site; refusing to cite it.")
    return criteria


def find_appeal_rules(facts: DenialFacts, on_start: OnStart | None = None) -> AppealRules:
    task = (
        "Find the insurer Aetna's official public web page that explains how a member appeals a denied medical "
        "claim (on aetna.com). Open it and report how to submit an appeal, how many days the member has to file, "
        "and the right to an external review, with the page title and its exact URL. "
        "Read only: do not sign in or submit anything."
    )
    rules = run_step(task, AppealRules, on_start, max_steps=40)
    if not policy_source_ok(rules.source_url):
        raise ValueError(f"Appeal rules came from {rules.source_url!r}, not the insurer's own site; refusing to cite it.")
    return rules


def file_appeal(
    claim_id: str, letter: str, approval: Approval, filing_code: str, on_start: OnStart | None = None
) -> AppealConfirmation:
    if approval.digest != approval_digest(checked(claim_id, CLAIM_ID), letter):
        raise PermissionError("Not approved: the customer must approve this exact letter for this claim.")
    task = (
        f"{portal_login_text()} Open My claims, open claim {claim_id}, click 'File an appeal'. "
        f"In 'Filing authorization code' enter {checked(filing_code, FILING_CODE)}. "
        "In the 'Appeal letter' box, enter exactly the text between <letter> tags. Tick the confirmation box, "
        "click 'Submit appeal', and report the confirmation number shown.\n"
        f"<letter>\n{strip_tags(letter)}\n</letter>"
    )
    conf = run_step(task, AppealConfirmation, on_start)
    checked(conf.confirmation_number, CONFIRMATION)
    return conf


def submit_claim(
    details: ClaimDetails, approval: Approval, code: str, on_start: OnStart | None = None
) -> ClaimSubmission:
    if approval.digest != approve_claim(details).digest:
        raise PermissionError("Not approved: the customer must approve these exact claim details.")
    one_line = {k: " ".join(v.split()) for k, v in details.model_dump().items()}  # customer text stays on one line
    task = (
        f"{portal_login_text()} Click 'Submit a claim'. Fill in the form with exactly these values: "
        f"Service description: {one_line['service']!r}. Date of service: {one_line['date_of_service']!r}. "
        f"Provider name: {one_line['provider']!r}. Amount billed: {one_line['amount']!r}. "
        + (f"Accident / incident details: {strip_tags(one_line['incident'])!r}. " if one_line["incident"] else "")
        + f"Claim authorization code: {checked(code, FILING_CODE)}. Tick the confirmation box, click 'Submit claim', "
        "and report the claim number and status shown. Do not change anything else."
    )
    result = run_step(task, ClaimSubmission, on_start)
    checked(result.claim_number, CLAIM_ID)
    return result


def check_status(confirmation_number: str, on_start: OnStart | None = None) -> AppealStatus:
    task = (
        f"{portal_login_text()} Open My appeals and report the status of appeal "
        f"{checked(confirmation_number, CONFIRMATION)}. "
        "Do not change anything."
    )
    return run_step(task, AppealStatus, on_start)


MAIL_LOGIN = "sign in to the mailbox with email address jordan.ellis@mail.example and password {}."
CLAIMS_DESK = "claims@aetna.example (simulated)"  # simulated mailbox: nothing is sent off the portal server


def read_bill(on_start: OnStart | None = None) -> ClaimDetails:
    task = (
        f"Go to {portal_url()}/mail and {MAIL_LOGIN.format(os.environ['PORTAL_PASSWORD'])} The inbox lists the "
        "newest email first. Open the email from 'Eastside Imaging Center' with the itemised bill for an MRI (not "
        "any email from the insurer). Report exactly as the bill shows them: the service with its CPT code, the date "
        "of service as YYYY-MM-DD, the provider, and the amount billed. Leave incident empty. Read only: do not "
        "reply, send or change anything."
    )
    return run_step(task, ClaimDetails, on_start)


def check_claim(claim_number: str, on_start: OnStart | None = None) -> ClaimStatus:
    task = (
        f"{portal_login_text()} Open My claims, open claim {checked(claim_number, CLAIM_ID)} and report its status "
        "exactly as shown. Do not file an appeal or change anything."
    )
    return run_step(task, ClaimStatus, on_start, max_steps=25)


def confirmation_email(claim_number: str, details: ClaimDetails) -> tuple[str, str]:
    body = (f"Claim {claim_number} has been filed in the member portal for Jordan Ellis (Member ID W448210533).\n"
            f"Service: {details.service}\nDate of service: {details.date_of_service}\nProvider: {details.provider}\n"
            f"Amount billed: {details.amount}")
    if details.incident:
        body += f"\nAccident / incident: {' '.join(details.incident.split())}"
    return f"Claim {claim_number} filed", body


def send_confirmation(
    claim_number: str, details: ClaimDetails, approval: Approval, on_start: OnStart | None = None
) -> EmailSent:
    """Part of the approved claim: the email text is built here from the approved details, never by the model."""
    if approval.digest != approve_claim(details).digest:
        raise PermissionError("Not approved: the customer must approve these exact claim details.")
    subject, body = confirmation_email(checked(claim_number, CLAIM_ID), details)
    task = (
        f"Go to {portal_url()}/mail and {MAIL_LOGIN.format(os.environ['PORTAL_PASSWORD'])} Click 'Compose'. "
        f"In 'To' enter {CLAIMS_DESK}. In 'Subject' enter {subject}. In 'Message' enter exactly the text between "
        "<message> tags. Click 'Send' and report the subject shown. Do not send anything else.\n"
        f"<message>\n{strip_tags(body)}\n</message>"
    )
    return run_step(task, EmailSent, on_start, max_steps=30)
