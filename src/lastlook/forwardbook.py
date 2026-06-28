"""
The forward book: the planned-outflow rollup.

A ConsolidatedVerdict whose cash.status == "confirmed" is money we plan to pay, bucketed on its
timing.release_date. One whose cash.status == "pending" (a HOLD or CALLBACK) is a caught problem; it
is pulled OUT of the confirmed total and listed on its own. That is the whole point: a flagged
instruction must not silently pollute the cash plan. The confirmed total is what treasury can stand
behind; the pending list is what is still in question.
"""
from __future__ import annotations
from decimal import Decimal

from lastlook.verdict import ConsolidatedVerdict
from lastlook.reconcile import normalize_amount


def _fmt(d: Decimal) -> str:
    """Plain string with thousands separators and two decimals, e.g. '4,710,750.00'."""
    return f"{d:,.2f}"


def build_forward_book(verdicts: list[ConsolidatedVerdict]) -> dict:
    confirmed_by_date: dict[str, Decimal] = {}
    confirmed_total = Decimal("0")
    pending: list[dict] = []
    pending_total = Decimal("0")

    for v in verdicts:
        amount = normalize_amount(v.amount)
        if v.cash.status == "confirmed":
            bucket = v.timing.release_date or "unscheduled"
            confirmed_by_date[bucket] = confirmed_by_date.get(bucket, Decimal("0")) + amount
            confirmed_total += amount
        else:  # "pending": held out of the confirmed total until resolved
            pending.append({
                "instruction_id": v.instruction_id,
                "counterparty": v.counterparty,
                "amount": v.amount,
                "decision": v.decision.value,
                "reason": v.defend.contradiction.why if v.defend.contradiction else v.timing.reason,
            })
            pending_total += amount

    return {
        "confirmed_by_date": {k: _fmt(d) for k, d in confirmed_by_date.items()},
        "confirmed_total": _fmt(confirmed_total),
        "pending": pending,
        "pending_total": _fmt(pending_total),
        "note": "pending items are held out of the confirmed total until resolved",
    }


if __name__ == "__main__":
    from lastlook.verdict import Decision, Defend, DefendState, Timing, Cash, Contradiction

    release = ConsolidatedVerdict(
        instruction_id="INV-RELEASE", counterparty="Northwind", amount="2,310,750.00",
        claimed_account="DE…B", decision=Decision.RELEASE,
        defend=Defend(DefendState.CONSISTENT, 0.97),
        timing=Timing("2026-06-30", "net-30 from invoice date"),
        cash=Cash("2,310,750.00", "confirmed", "adds to the planned outflow on 2026-06-30"),
    )
    hold = ConsolidatedVerdict(
        instruction_id="INV-HOLD", counterparty="Acme", amount="2,400,000.00",
        claimed_account="DE…A", decision=Decision.HOLD,
        defend=Defend(DefendState.CONTRADICTS, 0.95,
                      Contradiction("pay account A", "March change letter", "acct",
                                    "we moved to account B", "A was superseded by B")),
        timing=Timing(None, "held, not timed"),
        cash=Cash("2,400,000.00", "pending", "pulled from the confirmed outflow total"),
    )

    book = build_forward_book([release, hold])

    assert normalize_amount(book["confirmed_total"]) == Decimal("2310750.00"), book["confirmed_total"]
    assert "2026-06-30" in book["confirmed_by_date"], book["confirmed_by_date"]
    assert len(book["pending"]) == 1, book["pending"]
    assert normalize_amount(book["pending"][0]["amount"]) == Decimal("2400000.00"), book["pending"]
    assert normalize_amount(book["pending_total"]) == Decimal("2400000.00"), book["pending_total"]
    print("forward book OK")
