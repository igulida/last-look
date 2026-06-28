"""
Integration regression for the defend facet: the real fixtures, the real loaders, the real pipeline,
fully deterministic (no network). The LLM only extracts at runtime; the decision is plain code, so the
engine is exactly reproducible here from the vendor-master statuses. Proves the seams meet and the
consolidated verdict matches the scenario oracle, across TWO counterparties (one releases, one holds).

Run: PYTHONPATH=src python3 tests/test_defend_facet.py
Or:  PYTHONPATH=src pytest tests/test_defend_facet.py
"""
from __future__ import annotations
from pathlib import Path

from lastlook.evidence import load_held_evidence, load_inbox, load_oracle
from lastlook.pipeline import assess
from lastlook.verdict import Decision

SCENARIO = Path(__file__).resolve().parents[1] / "scenarios" / "payment"


def test_defend_facet_matches_oracle():
    inbox = load_inbox(SCENARIO)
    oracle = load_oracle(SCENARIO)
    assert inbox, "inbox should not be empty"
    assert len({i.cp for i in inbox}) >= 2, "expected two distinct counterparties"

    for instr in inbox:
        evidence = load_held_evidence(SCENARIO, instr.cp)
        v = assess(instr, evidence)
        expected = oracle[instr.instruction_id]
        assert v.decision.value == expected["decision"], (
            f"{instr.instruction_id}: decision {v.decision.value} != oracle {expected['decision']}")
        assert v.defend.state.value == expected["defend"], (
            f"{instr.instruction_id}: defend {v.defend.state.value} != oracle {expected['defend']}")

        if v.decision is Decision.HOLD:
            # the catch must carry its receipt: a cited conflicting document
            assert v.defend.contradiction is not None
            assert v.defend.contradiction.conflicting_doc
            assert v.cash.status == "pending"
        if v.decision is Decision.RELEASE:
            assert v.cash.status == "confirmed"


if __name__ == "__main__":
    test_defend_facet_matches_oracle()
    print("defend facet integration OK")
