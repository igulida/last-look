"""
The consolidated verdict: the one object Last Look returns per instruction.

This is the contract the whole engine is organised around. Every module fills one facet (defend,
timing, cash) and pipeline.py assembles them into a single ConsolidatedVerdict. The UI renders this as
one card and Act 2 walks it as one outcome. There is deliberately no "three jobs" type here; there is
one verdict with three facets.
"""
from __future__ import annotations
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any


class DefendState(str, Enum):
    CONSISTENT = "CONSISTENT"                     # the instruction agrees with everything we hold
    CONTRADICTS = "CONTRADICTS"                   # it conflicts with a specific held document
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"  # nothing to check it against; a human decides


class Decision(str, Enum):
    RELEASE = "RELEASE"     # clears, and we time it
    HOLD = "HOLD"           # contradicts; do not pay
    CALLBACK = "CALLBACK"   # cannot clear it on the evidence; a human resolves it


@dataclass(frozen=True)
class Contradiction:
    claim: str                  # what the instruction asserts
    conflicting_doc: str        # the held document it conflicts with
    clause_ref: str             # the specific clause or line
    clause_text: str            # the quoted evidence
    why: str                    # the plain reason these cannot both be true


@dataclass(frozen=True)
class Defend:
    state: DefendState
    confidence: float | None
    contradiction: Contradiction | None = None   # present when CONTRADICTS


@dataclass(frozen=True)
class Timing:
    """Illustrative, to validate with treasury. Never an autonomous transfer."""
    release_date: str | None        # ISO date, or None when not releasing
    reason: str                     # cites the term it read
    basis: dict[str, Any] = field(default_factory=dict)  # net_days, late_fee, criticality, statutory_max_days
    status: str = "illustrative, validate with treasury"


@dataclass(frozen=True)
class Cash:
    amount: str
    status: str                     # "confirmed" | "pending"
    forward_book_note: str          # what this does to the planned-outflow total


@dataclass(frozen=True)
class ConsolidatedVerdict:
    instruction_id: str
    counterparty: str
    amount: str
    claimed_account: str
    decision: Decision
    defend: Defend
    timing: Timing
    cash: Cash
    evidence: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["decision"] = self.decision.value
        d["defend"]["state"] = self.defend.state.value
        return d


def decide(defend: DefendState) -> Decision:
    """The one place three facets collapse into one headline. Cross-examine first, then time."""
    if defend is DefendState.CONTRADICTS:
        return Decision.HOLD
    if defend is DefendState.INSUFFICIENT_EVIDENCE:
        return Decision.CALLBACK
    return Decision.RELEASE


if __name__ == "__main__":
    assert decide(DefendState.CONTRADICTS) is Decision.HOLD
    assert decide(DefendState.INSUFFICIENT_EVIDENCE) is Decision.CALLBACK
    assert decide(DefendState.CONSISTENT) is Decision.RELEASE
    v = ConsolidatedVerdict(
        instruction_id="INV-1", counterparty="Acme", amount="2,400,000", claimed_account="DE…A",
        decision=Decision.HOLD,
        defend=Defend(DefendState.CONTRADICTS, 0.95,
                      Contradiction("pay account A", "March change letter", "acct",
                                    "we moved to account B", "A was superseded by B")),
        timing=Timing(None, "held, not timed"),
        cash=Cash("2,400,000", "pending", "pulled from the confirmed outflow total"),
    )
    assert v.to_dict()["decision"] == "HOLD"
    assert v.to_dict()["defend"]["state"] == "CONTRADICTS"
    print("verdict contract OK")
