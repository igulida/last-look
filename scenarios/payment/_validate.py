"""
Self-check for the two-counterparty payment fixture. Stdlib only (json, pathlib), no network.

The inbox names two different counterparties, each with its own corpus under cp/<cp>/:
  - the CLEAN instruction pays its counterparty's CURRENT account (no change letter needed);
  - the STALE instruction pays a counterparty account whose status is "superseded", and that
    counterparty's change letter retired exactly that account in favour of the current one.

Run:  python _validate.py   (from this directory)  ->  prints "fixture OK" on success.
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load(path):
    return json.loads((HERE / path).read_text(encoding="utf-8"))


def main():
    inbox = load("inbox.json")
    oracle = load("oracle.json")

    clean = [i for i in inbox if "clean" in i["note"].lower()]
    stale = [i for i in inbox if "stale" in i["note"].lower()]
    assert len(clean) == 1, "expected exactly one clean instruction"
    assert len(stale) == 1, "expected exactly one stale instruction"
    clean, stale = clean[0], stale[0]
    assert clean["cp"] != stale["cp"], "the two instructions must be different counterparties"

    # --- clean instruction: pays its counterparty's current account --------------
    cv = load(f"cp/{clean['cp']}/vendor.json")
    cinv = load(f"cp/{clean['cp']}/invoices.json")
    assert clean["claimed_account"] == cv["current_account"], \
        "clean instruction must claim its counterparty's current account"
    assert all(inv["account"] == cv["current_account"] for inv in cinv), \
        "all of the clean counterparty's invoices must be on its current account"
    assert not (HERE / "cp" / clean["cp"] / "change_letter.json").is_file(), \
        "the clean counterparty should have no change letter (it never moved banks)"

    # --- stale instruction: pays a superseded account the change letter retired --
    sv = load(f"cp/{stale['cp']}/vendor.json")
    sc = load(f"cp/{stale['cp']}/contract.json")
    sl = load(f"cp/{stale['cp']}/change_letter.json")
    superseded = {a["account"] for a in sv["accounts"] if a["status"] == "superseded"}
    assert superseded, "the stale counterparty needs at least one superseded account"
    assert stale["claimed_account"] in superseded, \
        "stale instruction must claim a superseded account"
    assert stale["claimed_account"] != sv["current_account"], \
        "the stale account must not also be the current account"
    assert sl["new_account"] == sv["current_account"], \
        "change letter new_account must equal the current account"
    assert sl["old_account"] == stale["claimed_account"], \
        "the stale instruction must point at the very account the change letter retired"
    bank_change = [c for c in sc["clauses"]
                   if "addendum" in c["text"].lower() and "account" in c["text"].lower()]
    assert bank_change, "the stale counterparty's contract must carry the bank-change clause"

    # --- oracle: an entry for both, with the expected verdict --------------------
    for instr, want_defend, want_decision in (
        (clean, "CONSISTENT", "RELEASE"),
        (stale, "CONTRADICTS", "HOLD"),
    ):
        iid = instr["instruction_id"]
        assert iid in oracle, f"oracle missing entry for {iid}"
        assert oracle[iid]["defend"] == want_defend, f"{iid}: defend should be {want_defend}"
        assert oracle[iid]["decision"] == want_decision, f"{iid}: decision should be {want_decision}"

    print("fixture OK")


if __name__ == "__main__":
    main()
