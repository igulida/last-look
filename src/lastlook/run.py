"""
Run a whole inbox offline: assess each instruction (per its counterparty's held corpus) into one
consolidated verdict, then roll the planned outflows into the forward book. The book is a byproduct of
the per-instruction decisions — a caught problem (HOLD or CALLBACK) is pulled out of the confirmed
total so it does not pollute the cash plan.

This is the DETERMINISTIC engine: no network, no OCR. The approved-accounts config is built from each
counterparty's vendor master, the account check is plain code, and the contract terms are parsed
deterministically on the RELEASE path. The genuine live path (OCR + LLM extraction, one call per step)
lives in serve.py's per-step endpoints; this module is what the tests and the CLI self-check exercise.
"""
from __future__ import annotations
from pathlib import Path

from lastlook.evidence import load_held_evidence, load_inbox
from lastlook.pipeline import assess
from lastlook.forwardbook import build_forward_book


def run_inbox(scenario_dir) -> dict:
    inbox = load_inbox(scenario_dir)

    held: dict[str, object] = {}        # cp -> HeldEvidence, loaded once per counterparty
    terms_box: dict[str, object] = {}   # cp -> parsed Terms, parsed once per counterparty (RELEASE path)

    def evidence_for(cp: str):
        if cp not in held:
            held[cp] = load_held_evidence(scenario_dir, cp)
        return held[cp]

    def get_terms_for(cp: str):
        def get_terms():
            if cp not in terms_box:
                from lastlook.rules import get_rules
                terms_box[cp], _ = get_rules(scenario_dir, cp, ocr=False)
            return terms_box[cp]
        return get_terms

    verdicts = [assess(instr, evidence_for(instr.cp), get_terms=get_terms_for(instr.cp))
                for instr in inbox]

    return {"verdicts": verdicts, "forward_book": build_forward_book(verdicts)}


if __name__ == "__main__":
    scen = Path(__file__).resolve().parents[2] / "scenarios" / "payment"
    out = run_inbox(scen)
    book = out["forward_book"]
    assert book["pending"], "expected a held (pending) item"
    assert any(v.decision.value == "RELEASE" for v in out["verdicts"]), "expected a release"
    assert any(v.decision.value == "HOLD" for v in out["verdicts"]), "expected a hold"
    cps = {v.counterparty for v in out["verdicts"]}
    assert len(cps) >= 2, f"expected two counterparties, got {cps}"
    print(f"run_inbox OK: confirmed {book['confirmed_total']} | pending {book['pending_total']} | {len(cps)} counterparties")
