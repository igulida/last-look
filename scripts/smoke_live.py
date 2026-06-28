"""Live end-to-end smoke of the genuine per-step engine: real document images -> Mistral OCR ->
LLM extraction (instruction data model + account facts) -> deterministic approved-accounts check ->
decision, checked against the oracle. This is the live counterpart of run.py (which is deterministic).

Run with a python that has mistralai installed; the key is found via lastlook._mistral.load_key.
"""
from pathlib import Path

from lastlook._mistral import make_client
from lastlook.accounts import build_approved, check_account, extract_account_facts, extract_instruction
from lastlook.evidence import load_held_evidence, load_inbox, load_oracle
from lastlook.ocr import ocr_text
from lastlook.verdict import decide

SCEN = Path(__file__).resolve().parents[1] / "scenarios" / "payment"
DOCS = SCEN / "docs"


def _account_doc(evidence):
    """The authoritative document for the approved account(s): a signed bank-change addendum, else the
    onboarding bank-account verification. Never an invoice."""
    cl = evidence.of_kind("change_letter")
    if cl:
        return cl[0].doc_id
    av = evidence.of_kind("account_verification")
    return av[0].doc_id if av else None


def main() -> int:
    client = make_client()  # raises without a key — fail-closed
    oracle = load_oracle(SCEN)
    ok = True
    for instr in load_inbox(SCEN):
        ev = load_held_evidence(SCEN, instr.cp)

        # read: OCR the instruction, LLM-extract its data model
        itext = ocr_text(DOCS / f"{instr.instruction_id}.png", client=client)
        ins = extract_instruction(itext, complete=None)
        claimed = ins.get("claimed_account") or instr.claimed_account

        # accounts: OCR the account-establishing doc, LLM-extract the facts, build the approved config
        adoc = _account_doc(ev)
        facts = extract_account_facts(ocr_text(DOCS / f"{adoc}.png", client=client)) if adoc else {}
        approved = build_approved(ev, facts=facts)

        # check + decide: deterministic
        d = check_account(claimed, approved)
        decision = decide(d.state)

        exp = oracle[instr.instruction_id]
        match = decision.value == exp["decision"] and d.state.value == exp["defend"]
        ok = ok and match
        print(f"\n{instr.instruction_id} [{instr.cp}]: {decision.value} / {d.state.value} "
              f"(oracle {exp['decision']}/{exp['defend']}) {'OK' if match else 'MISMATCH'}")
        print(f"    extracted account: {claimed}")
        print(f"    approved: {approved['approved']} | retired: {[r['account'] for r in approved['retired']]}")
        if d.contradiction:
            print(f"    receipt: {d.contradiction.conflicting_doc} | {d.contradiction.why}")

    print("\nLIVE SMOKE OK" if ok else "\nLIVE SMOKE MISMATCH")
    return 0 if ok else 1


if __name__ == "__main__":
    import sys
    sys.exit(main())
