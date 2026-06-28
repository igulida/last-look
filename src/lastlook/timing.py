"""
The timing facet: when is the last safe day to pay.

One deterministic function. It reads the net term off the already parsed Terms and answers a single
question: which day is the last safe day to release, late enough to keep the cash earning (working
capital / DPO), early enough never to trip the late penalty. It never moves money; the Timing it
returns keeps its "illustrative, validate with treasury" label, and flags critical or sole-source
counterparties so nobody stretches a vessel-bunkering vendor past due to earn float.
"""
from __future__ import annotations

from datetime import date, timedelta

from lastlook.models import Instruction, Terms
from lastlook.verdict import Timing


def _is_critical(text: str) -> bool:
    t = text.lower()
    return "critical" in t or "sole-source" in t or "sole source" in t


def compute_timing(
    instruction: Instruction,
    terms: Terms,
    *,
    today: str | None = None,  # accepted for interface symmetry; logic keys off the instruction date
) -> Timing:
    """Last-safe-day calculator: hold the float to the net-term due date, the last day you can pay
    without tripping the late penalty (working-capital / DPO optimisation). Pure, deterministic,
    stdlib dates only. Never an autonomous transfer."""
    basis: dict = {
        "net_days": terms.net_days,
        "late_fee": terms.late_fee_pct_month,
        "criticality": terms.criticality,
        "statutory_max_days": terms.statutory_max_days,
    }

    if terms.net_days is None:
        return Timing(
            release_date=None,
            reason="no net term found on the contract; route to a human",
            basis=basis,
        )

    start = date.fromisoformat(instruction.date)
    due_date = start + timedelta(days=terms.net_days)
    source = ", ".join(terms.source_refs) if terms.source_refs else "the contract terms"
    late = (
        f" Paying past it accrues {terms.late_fee_pct_month}% per month."
        if terms.late_fee_pct_month else ""
    )
    critical_note = ""
    if _is_critical(terms.criticality):
        critical_note = (
            f" Critical/sole-source counterparty: do not stretch past the due date ({due_date.isoformat()})."
        )

    # Hold the float to the net term: the due date is the last safe day to pay (keep the cash earning
    # until then, but never trip the penalty).
    reason = (
        f"Hold the cash to the last safe day: release on {due_date.isoformat()}, the net-{terms.net_days} "
        f"due date, within the {terms.statutory_max_days}-day statutory term (per {source})."
    ) + late + critical_note
    return Timing(release_date=due_date.isoformat(), reason=reason, basis=basis)


if __name__ == "__main__":
    instr = Instruction(
        instruction_id="INV-1",
        counterparty="Acme",
        amount="100,000",
        claimed_account="DE…A",
        date="2026-06-20",
        text="pay 100,000",
    )

    # (1) net 30: hold the float to the last safe day, the net-30 due date.
    terms_plain = Terms(net_days=30, late_fee_pct_month=1.5, source_refs=["cl. 4.1"])
    t1 = compute_timing(instr, terms_plain)
    assert t1.release_date == "2026-07-20", t1.release_date
    assert "last safe day" in t1.reason.lower(), t1.reason
    assert t1.status == "illustrative, validate with treasury"

    # (2) critical/sole-source: warn against stretching past the due date.
    terms_crit = Terms(net_days=30, late_fee_pct_month=1.5,
                       criticality="critical, sole-source vessel bunkering", source_refs=["4.1"])
    t2 = compute_timing(instr, terms_crit)
    assert "do not stretch" in t2.reason.lower(), t2.reason

    # (3) no net term -> route to a human, no date invented.
    t3 = compute_timing(instr, Terms(net_days=None, late_fee_pct_month=None))
    assert t3.release_date is None, t3.release_date

    print("timing OK")
