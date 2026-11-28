"""Match coverage criteria to the customer's medical record and draft the appeal letter."""

import re
from dataclasses import dataclass

from agent.steps import AppealRules, CoverageCriteria, DenialFacts

# Synthetic medical record for the demo customer. Each entry: (keywords it answers, evidence sentence).
RECORD: list[tuple[tuple[str, ...], str]] = [
    (
        ("conservative", "therapy", "weeks", "physical", "nsaid", "medication", "treatment"),
        "8 weeks of conservative therapy from 2026-08-17 to 2026-10-12: 12 supervised physical therapy sessions "
        "and daily naproxen 500 mg, without improvement (Dr. A. Okafor, Eastside Family Practice, note 2026-10-12).",
    ),
    (
        ("neurolog", "deficit", "weakness", "radicul", "foot drop", "numb", "red flag", "red-flag"),
        "New progressive neurological deficit: left ankle dorsiflexion weakness 4/5 and reduced left L5 sensation "
        "on 2026-10-12, worse than on 2026-09-21 (5/5).",
    ),
]

# Criteria naming a condition the customer does not have are never claimed, even if they mention therapy.
EXCLUDE = ("spondylolisthesis", "fracture", "trauma", "infect", "tumor", "cancer", "malignan", "cauda", "myelitis",
           "hospital", "surgery", "postoperative", "pregnan")

# shortcut: keyword matching, not a model; upgrade to an LLM judge if criteria wording varies beyond the demo case.


@dataclass(frozen=True)
class Evidence:
    criterion: str
    evidence: str | None

    @property
    def met(self) -> bool:
        return self.evidence is not None


def clean(criterion: str) -> str:
    """Policy lists end items with '; or', 'and' and footnote stars; the letter quotes the criterion alone."""
    return re.sub(r"(\s*[;,]?\s*\b(or|and)\s*$)|\*+", "", criterion.strip()).strip(" ;,")


RECORD_WEEKS = 8  # weeks of documented conservative therapy in the record


def supported(text: str, found: list[str]) -> bool:
    """A criterion is claimed only if every concept it requires is in the record, not just one keyword."""
    weeks = [int(w) for w in re.findall(r"(\d+)\s*weeks?", text)]
    if any(w > RECORD_WEEKS for w in weeks):
        return False
    if re.search(r"progress", text) and not any("progressive" in ev for ev in found):
        return False
    return bool(found)


def match_evidence(criteria: CoverageCriteria) -> list[Evidence]:
    rows = []
    for c in criteria.criteria:
        criterion = re.sub(r"</?\s*letter\s*>|[<>]", "", clean(c.text))
        text = criterion.lower()
        is_definition = text.split("=")[0].strip() in ("conservative therapy", "conservative management")
        excluded = is_definition or any(x in text for x in EXCLUDE)
        found = [ev for keys, ev in RECORD if any(k in text for k in keys)]
        rows.append(Evidence(criterion, " ".join(found) if not excluded and supported(text, found) else None))
    return rows


def draft_letter(
    facts: DenialFacts, criteria: CoverageCriteria, evidence: list[Evidence], rules: AppealRules | None = None
) -> str:
    met = [e for e in evidence if e.met]
    rules_line = (
        f"This appeal is filed within the {rules.deadline_days} days allowed by the insurer's published appeal "
        f"process ({rules.source_url}). If the denial is upheld, I request an external review.\n\n"
        if rules else ""
    )
    points = "\n".join(f"- Criterion: {e.criterion}\n  Evidence: {e.evidence}" for e in met)
    return f"""To: Aetna Appeals (simulated scenario)
Re: Request for internal appeal, claim {facts.claim_id}
Member: {facts.member_name}, Member ID W448210533, {facts.plan}
Service: {facts.service} (CPT {facts.cpt_code}), date of service {facts.date_of_service}

I am requesting an internal appeal of the denial of this claim (reason code {facts.reason_code}, "not medically
necessary"). The denial says the submitted information did not show that the coverage criteria in
{facts.policy_cited} were met.

My medical records document that the published coverage criteria for this service are met. Source:
{criteria.source_title} ({criteria.source_url}).

{points}

{rules_line}Because these criteria are met, the MRI was medically necessary. I ask that you reverse the denial and process the claim for payment. Please confirm receipt of this appeal in writing.

Sincerely,
{facts.member_name}"""
