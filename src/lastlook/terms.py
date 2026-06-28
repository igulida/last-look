"""
Deterministic TERMS parser — the tail of the engine. The LLM already did the hard
semantic judgement upstream; here we just read the known clause text with regex.
Productionising to arbitrary contracts means swapping these regexes for LLM extraction.
"""
from __future__ import annotations
import re

from lastlook.models import Terms, HeldEvidence, EvidenceItem

# "net 30", "net 30 days" -> 30
_NET = re.compile(r"net\s+(\d+)", re.IGNORECASE)
# "1.5% per month" or "(1.5%) per month" -> 1.5
_LATE_FEE = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*\)?\s*per\s+month", re.IGNORECASE)


def parse_terms(evidence: HeldEvidence) -> Terms:
    """Read the net term and the late-payment penalty off the contract_clause evidence,
    deterministically. A term that is not present stays None (do not invent it)."""
    net_days: int | None = None
    late_fee_pct_month: float | None = None
    source_refs: list[str] = []

    def cite(item: EvidenceItem) -> None:
        ref = item.meta.get("clause_ref")
        if ref and ref not in source_refs:
            source_refs.append(ref)

    for item in evidence.of_kind("contract_clause"):
        text = item.text

        if net_days is None and (m := _NET.search(text)):
            net_days = int(m.group(1))
            cite(item)

        if late_fee_pct_month is None and (m := _LATE_FEE.search(text)):
            late_fee_pct_month = float(m.group(1))
            cite(item)

    return Terms(
        net_days=net_days,
        late_fee_pct_month=late_fee_pct_month,
        statutory_max_days=30,
        criticality=evidence.criticality,
        source_refs=source_refs,
    )


if __name__ == "__main__":
    ev = HeldEvidence(
        counterparty="Acme Bunkering Ltd",
        current_account="GB00ACME00001",
        criticality="critical, sole-source vessel bunkering",
        items=[
            EvidenceItem(
                doc_id="MSA-2024-0417",
                kind="contract_clause",
                text="Buyer shall pay each undisputed invoice within net 30 days of the invoice date.",
                meta={"clause_ref": "4.1"},
            ),
            EvidenceItem(
                doc_id="MSA-2024-0417",
                kind="contract_clause",
                text="Unpaid amounts accrue interest at 1.5% per month from the due date.",
                meta={"clause_ref": "4.5"},
            ),
        ],
    )

    terms = parse_terms(ev)
    assert terms.net_days == 30, terms.net_days
    assert terms.late_fee_pct_month == 1.5, terms.late_fee_pct_month
    assert terms.source_refs, terms.source_refs
    print("terms OK")
