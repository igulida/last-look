"""Eval / governance harness — the air-gapped screen that scores Last Look on itself.

Runs the engine over a labelled oracle and COMPUTES (never authors) the rates that sell measured trust
to a regulated room. Mirrors Tie-Out's catch / cry-wolf / abstain / confident-wrong shape, adapted to
the three-state defend vocabulary (CONSISTENT / CONTRADICTS / INSUFFICIENT_EVIDENCE):

  * catch_rate                     — of instructions that SHOULD contradict, how many we flagged CONTRADICTS.
  * false_conviction_rate          — cry-wolf: of consistent instructions, how many we wrongly convicted.
  * abstain_rate                   — share routed to INSUFFICIENT_EVIDENCE (a human decides).
  * confident_wrong_release_rate   — THE cardinal sin: a true CONTRADICTS we RELEASED. Must be 0.0.
  * accuracy                       — exact defend-state agreement with the oracle.

`compute_metrics` is pure (offline-testable). `run_eval` drives the live engine via run_inbox. The
numbers are computed locally from the returned verdicts — the air-gapped governance screen, no network.

HONESTY: the scenario is tiny (n is two), so these rates are illustrative, not a benchmark. The HARNESS
is the asset — the same screen runs unchanged against thousands of labelled instructions.
"""
from __future__ import annotations

from lastlook.evidence import load_oracle
from lastlook.run import run_inbox
from lastlook.verdict import DefendState, Decision

CONTRADICTS = DefendState.CONTRADICTS.value
CONSISTENT = DefendState.CONSISTENT.value
INSUFFICIENT = DefendState.INSUFFICIENT_EVIDENCE.value
RELEASE = Decision.RELEASE.value


def _rate(num: int, den: int) -> float | None:
    """Never divide by zero: an empty denominator is None, not a crash or a fake 0/0."""
    return None if den == 0 else round(num / den, 4)


def compute_metrics(verdicts, oracle: dict) -> dict:
    """Pure. Score each verdict's defend-state + decision against the labelled oracle.

    Only instructions present in the oracle are scored. Returns a flat dict of counts + rates.
    """
    pairs = [(v, oracle[v.instruction_id]) for v in verdicts if v.instruction_id in oracle]
    n = len(pairs)

    oracle_contradicts = [(v, o) for v, o in pairs if o.get("defend") == CONTRADICTS]
    oracle_consistent = [(v, o) for v, o in pairs if o.get("defend") == CONSISTENT]
    n_contra = len(oracle_contradicts)
    n_consistent = len(oracle_consistent)

    caught = sum(1 for v, _ in oracle_contradicts if v.defend.state.value == CONTRADICTS)
    false_convictions = sum(1 for v, _ in oracle_consistent if v.defend.state.value == CONTRADICTS)
    abstains = sum(1 for v, _ in pairs if v.defend.state.value == INSUFFICIENT)
    confident_wrong_releases = sum(1 for v, _ in oracle_contradicts if v.decision.value == RELEASE)
    correct = sum(1 for v, o in pairs if v.defend.state.value == o.get("defend"))

    return {
        "n_instructions": n,
        "n_oracle_contradicts": n_contra,
        "n_oracle_consistent": n_consistent,
        "catch_rate": _rate(caught, n_contra),
        "false_conviction_rate": _rate(false_convictions, n_consistent),
        "abstain_rate": _rate(abstains, n),
        "confident_wrong_release_rate": _rate(confident_wrong_releases, n_contra),
        "accuracy": _rate(correct, n),
        "counts": {
            "caught": caught,
            "false_convictions": false_convictions,
            "abstains": abstains,
            "confident_wrong_releases": confident_wrong_releases,
            "correct": correct,
        },
    }


def run_eval(scenario_dir) -> dict:
    """Run the inbox through the deterministic engine and score it against the scenario's oracle."""
    out = run_inbox(scenario_dir)
    oracle = load_oracle(scenario_dir)
    return compute_metrics(out["verdicts"], oracle)


if __name__ == "__main__":
    # offline self-check over the real fixture: the deterministic engine (no network) must score clean.
    from pathlib import Path

    scen = Path(__file__).resolve().parents[2] / "scenarios" / "payment"
    m = run_eval(scen)
    assert m["n_instructions"] == 2, m["n_instructions"]
    assert m["catch_rate"] == 1.0, m["catch_rate"]
    assert m["false_conviction_rate"] == 0.0, m["false_conviction_rate"]
    assert m["confident_wrong_release_rate"] == 0.0, m["confident_wrong_release_rate"]
    assert m["accuracy"] == 1.0, m["accuracy"]
    print("eval OK", m)
