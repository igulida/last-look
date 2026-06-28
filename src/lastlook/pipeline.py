"""
Orchestrate ONE instruction into ONE ConsolidatedVerdict.

This is the spine: it builds the counterparty's approved-accounts config (from facts the LLM
extracted from the held documents, or deterministically from the vendor master offline), runs the
deterministic account check, collapses that into the single headline decision, then fills the timing
and cash facets and the cited evidence. It is fail-closed by construction: if nothing on file lets us
check the account, the instruction is unverifiable (INSUFFICIENT_EVIDENCE -> CALLBACK, cash pending).
We never fabricate a RELEASE. The model only extracts; this code decides.
"""
from __future__ import annotations

from lastlook.models import Instruction, HeldEvidence
from lastlook import verdict
from lastlook.accounts import build_approved, check_account
from lastlook.verdict import (
    ConsolidatedVerdict,
    Defend,
    DefendState,
    Decision,
    Timing,
    Cash,
)


def assess(instruction: Instruction, evidence: HeldEvidence, *, facts: dict | None = None,
           get_terms=None) -> ConsolidatedVerdict:
    """Read one instruction against the held corpus and return one consolidated verdict.

    Build the approved-accounts config, run the deterministic check (defend), collapse to a decision,
    then fill timing + cash + cited evidence. `facts` is an optional live LLM extraction of the
    account-bearing document; when absent the config is built deterministically from the vendor master
    (offline, no network). Fail-closed: an unverifiable account is CALLBACK with pending cash.

    `get_terms` is a lazy callable returning the contract Terms. It is only invoked on the RELEASE
    path (you do not time a held payment), so the contract is parsed only when a payment clears, and
    only once (the caller memoises and caches it). When absent, terms are parsed from the evidence.
    """
    # (1) defend facet: LLM-built config, deterministic check; fail-closed to abstain
    try:
        defend = check_account(instruction.claimed_account, build_approved(evidence, facts=facts))
    except Exception:
        defend = Defend(DefendState.INSUFFICIENT_EVIDENCE, 0.0)

    # (2) the one place three facets collapse into one headline
    decision = verdict.decide(defend.state)

    # (3) timing + cash facets. Timing is only meaningful when we are releasing; on a HOLD or CALLBACK
    #     the payment is moot and its cash is pulled out of the confirmed outflow total.
    if decision is Decision.RELEASE:
        from lastlook.timing import compute_timing
        try:
            terms = get_terms() if get_terms is not None else None
            if terms is None:
                from lastlook.terms import parse_terms
                terms = parse_terms(evidence)
            timing = compute_timing(instruction, terms)
        except Exception:
            timing = Timing(release_date=None,
                            reason="could not read the governing terms; confirm the date with treasury",
                            basis={})
        when = timing.release_date or "unscheduled"
        cash = Cash(instruction.amount, "confirmed", f"booked as a planned outflow ({when})")
    else:
        timing = Timing(release_date=None,
                        reason="held, not timed" if decision is Decision.HOLD else "callback, not timed",
                        basis={})
        cash = Cash(instruction.amount, "pending",
                    "pulled from the confirmed outflow total, pending resolution")

    # (4) cited evidence: the held document the contradiction points at, when present
    evidence_list: list[dict] = []
    if defend.contradiction is not None:
        c = defend.contradiction
        evidence_list.append(
            {
                "doc": c.conflicting_doc,
                "clause_ref": c.clause_ref,
                "clause_text": c.clause_text,
                "why": c.why,
            }
        )

    # (5) assemble
    return ConsolidatedVerdict(
        instruction_id=instruction.instruction_id,
        counterparty=instruction.counterparty,
        amount=instruction.amount,
        claimed_account=instruction.claimed_account,
        decision=decision,
        defend=defend,
        timing=timing,
        cash=cash,
        evidence=evidence_list,
    )


if __name__ == "__main__":
    from lastlook.models import EvidenceItem

    held = HeldEvidence(
        counterparty="Acme",
        current_account="DE…B",
        criticality="critical, sole-source vessel bunkering",
        items=[
            EvidenceItem("vendor-master", "vendor_master", "…", {
                "current_account": "DE…B",
                "accounts": [
                    {"account": "DE…B", "status": "current"},
                    {"account": "DE…A", "status": "superseded", "until": "2026-03-01"},
                ]}),
            EvidenceItem("LTR-03", "change_letter", "…", {
                "old_account": "DE…A", "new_account": "DE…B", "date": "2026-03-01"}),
        ],
    )
    empty = HeldEvidence(counterparty="Acme", current_account="", criticality="")  # nothing on file

    clean = Instruction("INV-clean", "Acme", "2,400,000", "DE…B", "2026-06-20", "Pay to DE…B")
    stale = Instruction("INV-stale", "Acme", "2,400,000", "DE…A", "2026-06-20", "Pay to DE…A")

    # consistent account -> RELEASE, no cited evidence
    v_clean = assess(clean, held)
    assert v_clean.decision is Decision.RELEASE, v_clean.decision
    assert v_clean.cash.status == "confirmed", v_clean.cash.status
    assert v_clean.evidence == []

    # retired account -> HOLD, with the retiring document cited (deterministic check)
    v_stale = assess(stale, held)
    assert v_stale.decision is Decision.HOLD, v_stale.decision
    assert v_stale.cash.status == "pending", v_stale.cash.status
    assert v_stale.evidence and v_stale.evidence[0]["doc"] == "LTR-03", v_stale.evidence

    # nothing on file -> CALLBACK (abstain), never a fabricated RELEASE
    v_fail = assess(clean, empty)
    assert v_fail.decision is Decision.CALLBACK, v_fail.decision
    assert v_fail.cash.status == "pending", v_fail.cash.status
    assert v_fail.defend.state is DefendState.INSUFFICIENT_EVIDENCE

    print("pipeline OK")
