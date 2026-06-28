"""Approved-accounts: the LLM EXTRACTS, deterministic code DECIDES.

This is the defend facet, restructured so the model never makes the money call. The split:

  * the LLM reads an unstructured document and EXTRACTS structured facts
    - extract_instruction(text)      -> {claimed_account, amount, counterparty}
    - extract_account_facts(text)    -> {mentions_change, old_account, new_account,
                                         effective_date, accounts: [...]}
  * deterministic code BUILDS our own approved-accounts config from those facts
    - build_approved(evidence, facts=None) -> {counterparty, approved, retired, source}
  * deterministic code DECIDES by set membership, and cites the document that retired the account
    - check_account(claimed_account, approved) -> Defend

So the hero catch (a payment to a superseded account) is found by plain code: the LLM pulled the new
account off the signed change letter and wrote it to the approved list, struck the old one, and the
deterministic check sees the instruction's account is on the retired list. The model extracts; the
gate decides. Both LLM extractors are fail-closed: any API or parse error returns {} (no facts), which
makes the downstream check abstain rather than guess.

Offline (no facts passed), build_approved derives the same config from the vendor master statuses and
the change-letter metadata, so the engine and its tests run deterministically with no network.
"""
from __future__ import annotations

import json
from typing import Callable

try:  # package import, and run-as-script (PYTHONPATH=src python3 src/lastlook/accounts.py)
    from ._mistral import JUDGE_MODEL, make_client
    from .models import HeldEvidence, Instruction
    from .verdict import Contradiction, Defend, DefendState
except ImportError:  # pragma: no cover
    from lastlook._mistral import JUDGE_MODEL, make_client
    from lastlook.models import HeldEvidence, Instruction
    from lastlook.verdict import Contradiction, Defend, DefendState


Complete = Callable[[str, str], str]


def _real_complete(system: str, user: str) -> str:
    client = make_client()
    r = client.chat.complete(
        model=JUDGE_MODEL,
        temperature=0,
        response_format={"type": "json_object"},
        messages=[{"role": "system", "content": system},
                  {"role": "user", "content": user}],
    )
    return r.choices[0].message.content


# --------------------------------------------------------------------------- LLM extraction
_INSTRUCTION_SYS = (
    "You extract the data model from an outbound payment instruction. Read the document text and "
    "return ONLY compact JSON: "
    '{"counterparty": "<who is being paid>", "amount": "<the amount, digits and separators only, '
    'no currency word>", "claimed_account": "<the IBAN / account the instruction says to pay, '
    'verbatim>"}. Copy values exactly as written; do not normalise or invent. Use "" for a field the '
    "text does not state."
)

_ACCOUNTS_SYS = (
    "You extract bank-account facts from an AUTHORITATIVE account document a payments team holds about "
    "a counterparty: a signed bank-account-change addendum, or a bank-account verification / onboarding "
    "approval record. Return ONLY compact JSON: "
    '{"mentions_change": true|false, "old_account": "<superseded IBAN, or \\"\\">", '
    '"new_account": "<new IBAN the document moves payments to, or \\"\\">", '
    '"effective_date": "<YYYY-MM-DD the change takes effect, or \\"\\">", '
    '"accounts": ["<every IBAN the document states is the approved account>"]}.\n'
    "Rules:\n"
    "- A change addendum moves payments from an old account to a new one: set mentions_change true and "
    "fill old_account, new_account, effective_date; put both in accounts.\n"
    "- A verification / onboarding record states the approved account: mentions_change false, accounts "
    "is the approved IBAN(s).\n"
    "- Copy IBANs verbatim, including spacing. Extract only what the text states; never invent."
)


def _complete(complete: Complete | None, system: str, user: str) -> dict:
    """Run an extractor and parse its JSON. Fail-closed: any error returns {} (no facts)."""
    fn = complete or _real_complete
    try:
        return json.loads(fn(system, user))
    except Exception:  # noqa: BLE001 — API / parse failure -> no facts, never fabricate
        return {}


def extract_instruction(text: str, *, complete: Complete | None = None) -> dict:
    """LLM: pull {counterparty, amount, claimed_account} off the instruction text. {} on failure."""
    obj = _complete(complete, _INSTRUCTION_SYS,
                    f"PAYMENT INSTRUCTION TEXT:\n\n{text}\n\nReturn the JSON contract.")
    if not isinstance(obj, dict):
        return {}
    return {
        "counterparty": str(obj.get("counterparty") or ""),
        "amount": str(obj.get("amount") or ""),
        "claimed_account": str(obj.get("claimed_account") or ""),
    }


def extract_account_facts(text: str, *, complete: Complete | None = None) -> dict:
    """LLM: pull account facts off a held document (change letter or invoice). {} on failure."""
    obj = _complete(complete, _ACCOUNTS_SYS,
                    f"HELD DOCUMENT TEXT:\n\n{text}\n\nReturn the JSON contract.")
    if not isinstance(obj, dict):
        return {}
    accounts = obj.get("accounts") or []
    return {
        "mentions_change": bool(obj.get("mentions_change")),
        "old_account": str(obj.get("old_account") or ""),
        "new_account": str(obj.get("new_account") or ""),
        "effective_date": str(obj.get("effective_date") or ""),
        "accounts": [str(a) for a in accounts if a],
    }


# --------------------------------------------------------------------------- deterministic config + gate
def _norm(acct: str) -> str:
    """Compare IBANs ignoring spacing and case; keep the display form elsewhere."""
    return "".join((acct or "").split()).upper()


def build_approved(evidence: HeldEvidence, *, facts: dict | None = None) -> dict:
    """Build our own approved-accounts config for one counterparty.

    Deterministic. The baseline comes from the vendor master account statuses; when `facts` (a live
    LLM extraction) is supplied, it overlays them — a change letter's new account is approved and its
    old account retired, an invoice's remit accounts are approved. Retired accounts carry the document
    and date that retired them, so the check can cite them.
    """
    cl = evidence.of_kind("change_letter")
    cl_doc = cl[0].doc_id if cl else ""
    approved: list[str] = []
    retired: list[dict] = []

    def approve(acct: str) -> None:
        if acct and not any(_norm(a) == _norm(acct) for a in approved) \
                and not any(_norm(r["account"]) == _norm(acct) for r in retired):
            approved.append(acct)

    def retire(acct: str, by_doc: str, on: str, replaced_by: str) -> None:
        if acct and not any(_norm(r["account"]) == _norm(acct) for r in retired):
            retired.append({"account": acct, "by_doc": by_doc, "on": on, "replaced_by": replaced_by})

    # baseline: vendor master statuses
    vm = evidence.of_kind("vendor_master")
    for a in (vm[0].meta.get("accounts", []) if vm else []):
        if a.get("status") == "current":
            approve(a.get("account"))
        else:
            retire(a.get("account"), cl_doc, a.get("until", ""), evidence.current_account)

    # overlay live LLM facts
    if facts:
        if facts.get("mentions_change") and facts.get("new_account"):
            new, old = facts["new_account"], facts.get("old_account") or ""
            retire(old, cl_doc, facts.get("effective_date", ""), new)
            approve(new)
        for acct in facts.get("accounts", []):
            approve(acct)

    if cl_doc:
        source = "the signed bank-change addendum"
    elif evidence.of_kind("account_verification"):
        source = "the onboarding bank-account verification"
    else:
        source = "the vendor master"

    return {
        "counterparty": evidence.counterparty,
        "approved": approved,
        "retired": retired,
        "source": source,
    }


def check_account(claimed_account: str, approved: dict) -> Defend:
    """Deterministic decision: is the claimed account on the approved list? Cite the retiring document."""
    n = _norm(claimed_account)
    if any(_norm(a) == n for a in approved.get("approved", [])):
        return Defend(DefendState.CONSISTENT, 1.0)

    for r in approved.get("retired", []):
        if _norm(r["account"]) == n:
            on = f" on {r['on']}" if r.get("on") else ""
            return Defend(DefendState.CONTRADICTS, 1.0, Contradiction(
                claim=f"pay account {claimed_account}",
                conflicting_doc=r.get("by_doc") or "the bank-change letter",
                clause_ref=r.get("on") or "",
                clause_text=f"account {r['account']} was retired{on}; payments moved to {r.get('replaced_by') or 'the new account'}",
                why=(f"the instruction pays {claimed_account}, an account this counterparty retired. "
                     f"The signed change on file moved payments to {r.get('replaced_by') or 'a new account'} "
                     f"and struck this one from the approved list."),
            ))

    if not approved.get("approved"):
        return Defend(DefendState.INSUFFICIENT_EVIDENCE, 0.0)

    # known counterparty, account we were never told to pay
    return Defend(DefendState.CONTRADICTS, 1.0, Contradiction(
        claim=f"pay account {claimed_account}",
        conflicting_doc="vendor-master",
        clause_ref="approved accounts",
        clause_text=f"approved: {', '.join(approved['approved'])}",
        why=(f"the instruction pays {claimed_account}, which is not on the vendor master, the controlled "
             f"list of approved accounts for this counterparty."),
    ))


def defend(instruction: Instruction, evidence: HeldEvidence, *, facts: dict | None = None) -> Defend:
    """Convenience: build the config and run the check. Used by the offline pipeline (facts=None)."""
    return check_account(instruction.claimed_account, build_approved(evidence, facts=facts))


if __name__ == "__main__":
    from lastlook.models import EvidenceItem

    ev = HeldEvidence(
        counterparty="Meridian Bunkering & Vessel Supply B.V.",
        current_account="NL42 INGB 0007 6543 21",
        criticality="critical, sole-source vessel bunkering",
        items=[
            EvidenceItem("vendor-master", "vendor_master", "…", {
                "current_account": "NL42 INGB 0007 6543 21",
                "accounts": [
                    {"account": "NL42 INGB 0007 6543 21", "status": "current", "since": "2026-03-15"},
                    {"account": "NL18 RABO 0123 4567 89", "status": "superseded", "until": "2026-03-15"},
                ]}),
            EvidenceItem("BCL-2026-0310", "change_letter", "…", {
                "old_account": "NL18 RABO 0123 4567 89", "new_account": "NL42 INGB 0007 6543 21",
                "date": "2026-03-15"}),
        ],
    )

    # deterministic build (offline, from vendor-master statuses)
    ap = build_approved(ev)
    assert ap["approved"] == ["NL42 INGB 0007 6543 21"], ap
    assert ap["retired"] and ap["retired"][0]["account"] == "NL18 RABO 0123 4567 89", ap
    assert ap["retired"][0]["by_doc"] == "BCL-2026-0310", ap

    # current account clears
    d_ok = check_account("NL42 INGB 0007 6543 21", ap)
    assert d_ok.state is DefendState.CONSISTENT, d_ok

    # the retired account is held, with a cited document (spacing-insensitive)
    d_bad = check_account("NL18RABO0123456789", ap)
    assert d_bad.state is DefendState.CONTRADICTS and d_bad.contradiction.conflicting_doc == "BCL-2026-0310", d_bad

    # live facts overlay: same outcome built from an LLM change-letter extraction
    facts = {"mentions_change": True, "old_account": "NL18 RABO 0123 4567 89",
             "new_account": "NL42 INGB 0007 6543 21", "effective_date": "2026-03-15",
             "accounts": ["NL18 RABO 0123 4567 89", "NL42 INGB 0007 6543 21"]}
    ap2 = build_approved(HeldEvidence(ev.counterparty, ev.current_account, ev.criticality,
                                      [it for it in ev.items if it.kind == "change_letter"]), facts=facts)
    assert ap2["approved"] == ["NL42 INGB 0007 6543 21"], ap2
    assert ap2["retired"][0]["account"] == "NL18 RABO 0123 4567 89", ap2

    # an unknown account on a known counterparty is held, not released
    d_unknown = check_account("GB99 XXXX 0000 0000 0000 00", ap)
    assert d_unknown.state is DefendState.CONTRADICTS, d_unknown

    # nothing on file -> abstain, never guess
    d_abstain = check_account("NL42 INGB 0007 6543 21", {"approved": [], "retired": []})
    assert d_abstain.state is DefendState.INSUFFICIENT_EVIDENCE, d_abstain

    # fail-closed extractors: a parse/API error yields empty facts (no change, no accounts), so
    # build_approved falls back to the deterministic baseline rather than guessing.
    assert extract_instruction("x", complete=lambda s, u: "not json") == {
        "counterparty": "", "amount": "", "claimed_account": ""}
    boom = extract_account_facts("x", complete=lambda s, u: (_ for _ in ()).throw(RuntimeError("boom")))
    assert boom["mentions_change"] is False and boom["accounts"] == [], boom

    print("accounts OK")
