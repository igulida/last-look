"""
Deterministic numeric primitives, cloned from the Tie-Out chassis.

These are the low-level, must-not-break arithmetic helpers (parse an amount, compare two amounts,
foot a list). They feed the deterministic corroboration spine in Last Look (does the instructed
amount match the invoice, is this account the current one), never the headline judgement, which is
the cross-document contradiction call in judge.py.

Three-state by design: a comparison with no usable confidence does NOT silently become agreement, it
abstains. A confident-wrong "these agree" is the one failure we never ship.
"""
from __future__ import annotations
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import Enum

_MAG = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}


class Match(str, Enum):
    AGREES = "AGREES"              # numbers agree, with usable confidence
    DISAGREES = "DISAGREES"       # numbers disagree beyond tolerance
    ABSTAIN = "ABSTAIN"           # cannot assert either way, never guess


def normalize_amount(s) -> Decimal:
    """'€48,200.00' -> 48200, '48.2M' -> 48200000, '(1,200)' -> -1200. Raises on garbage (never 0)."""
    if s is None:
        raise ValueError("None amount")
    if isinstance(s, Decimal):
        return s
    t = str(s).strip()
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()")
    t = re.sub(r"[^\d.,KMBkmb-]", "", t)
    mag = 1
    if t and t[-1] in "KMBkmb":
        mag = _MAG[t[-1].upper()]
        t = t[:-1]
    t = t.replace(",", "")  # ponytail: '.' decimal, ',' thousands; locale-flip is a build-phase TODO
    if t in ("", "-", "."):
        raise ValueError(f"unparseable amount: {s!r}")
    try:
        val = Decimal(t) * mag
    except InvalidOperation as e:
        raise ValueError(f"unparseable amount: {s!r}") from e
    return -val if neg else val


def same_quantity(a: Decimal, b: Decimal, tol: Decimal = Decimal("0.01")) -> bool:
    return abs(a - b) <= tol


@dataclass(frozen=True)
class Finding:
    state: Match
    delta: Decimal | None
    reason: str


def classify_pair(a, b, *, confidence: float | None, abstain_below: float = 0.6,
                  tol: Decimal = Decimal("0.01")) -> Finding:
    """Compare two figures into a three-state Finding.

    `confidence` is the upstream confidence that a and b are the same quantity. None or < abstain_below
    => ABSTAIN, regardless of the arithmetic, because a confident-wrong agreement is the one failure we
    must never ship.
    """
    if confidence is None or confidence < abstain_below:
        return Finding(Match.ABSTAIN, None,
                       f"abstain: identity confidence {confidence} < {abstain_below}")
    av, bv = normalize_amount(a), normalize_amount(b)
    delta = bv - av
    if same_quantity(av, bv, tol):
        return Finding(Match.AGREES, delta, "values agree within tolerance")
    return Finding(Match.DISAGREES, delta, f"values disagree by {delta}")


if __name__ == "__main__":
    # ponytail: smallest runnable check that fails if the money path breaks.
    assert normalize_amount("€48,200.00") == Decimal("48200")
    assert normalize_amount("48.2M") == Decimal("48200000")
    assert normalize_amount("(1,200)") == Decimal("-1200")
    assert same_quantity(Decimal("100"), Decimal("100.005"))
    assert classify_pair("100", "100", confidence=0.9).state is Match.AGREES
    assert classify_pair("100", "200", confidence=0.9).state is Match.DISAGREES
    assert classify_pair("100", "100", confidence=0.4).state is Match.ABSTAIN
    try:
        normalize_amount("nonsense")
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError on garbage")
    print("reconcile primitives OK")
