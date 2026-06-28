"""
Evidence loader for the Last Look engine.

Reads a scenario directory of JSON fixtures (shape defined in models.py) and turns it into the
typed corpus the judge cross-examines an instruction against. Three entry points:

  load_held_evidence(scenario_dir) -> HeldEvidence   # the documents we already hold
  load_inbox(scenario_dir)         -> list[Instruction]
  load_oracle(scenario_dir)        -> dict            # expected verdicts, for scoring

Only stdlib. Every read fails loudly (raises with the offending path) rather than returning empty,
so a missing or malformed fixture surfaces as a clear error instead of a silently passing demo.
"""
from __future__ import annotations

import json
from pathlib import Path

from lastlook.models import EvidenceItem, HeldEvidence, Instruction


def _read_json(scenario_dir: Path, name: str):
    """Read and parse one fixture file, naming the path in any failure."""
    path = scenario_dir / name
    if not path.is_file():
        raise FileNotFoundError(f"missing fixture: {path}")
    try:
        with path.open(encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as exc:
        raise ValueError(f"malformed JSON in {path}: {exc}") from exc


def _require(obj, key, path):
    """Fetch a required key, raising a path-aware error if absent."""
    try:
        return obj[key]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"{path}: missing required field {key!r}") from exc


def cp_dir(scenario_dir, cp: str) -> Path:
    """The folder holding one counterparty's corpus: scenarios/<name>/cp/<cp>/."""
    return Path(scenario_dir) / "cp" / cp


def load_held_evidence(scenario_dir, cp: str) -> HeldEvidence:
    """Assemble everything we hold about ONE counterparty (cp) into one citable corpus.

    The change letter is optional: a counterparty that never moved banks simply has none.
    """
    base = cp_dir(scenario_dir, cp)

    vendor = _read_json(base, "vendor.json")
    contract = _read_json(base, "contract.json")
    invoices = _read_json(base, "invoices.json")
    letter = json.loads((base / "change_letter.json").read_text(encoding="utf-8")) \
        if (base / "change_letter.json").is_file() else None

    vpath = base / "vendor.json"
    counterparty = _require(vendor, "counterparty", vpath)
    current_account = _require(vendor, "current_account", vpath)
    criticality = _require(vendor, "criticality", vpath)
    accounts = vendor.get("accounts", [])

    items: list[EvidenceItem] = []

    # vendor master: the one-line summary of which account is live and which were superseded.
    summary = "; ".join(
        f"{a.get('account')} [{a.get('status')}]" for a in accounts
    ) or "no account history recorded"
    items.append(EvidenceItem(
        doc_id="vendor-master",
        kind="vendor_master",
        text=f"Vendor master for {counterparty}. Current account {current_account}. Accounts: {summary}.",
        meta={"current_account": current_account, "accounts": accounts},
    ))

    # contract clauses: net terms, late fee, the bank-change rule.
    cpath = base / "contract.json"
    contract_doc = _require(contract, "doc_id", cpath)
    for clause in _require(contract, "clauses", cpath):
        ref = _require(clause, "clause_ref", cpath)
        items.append(EvidenceItem(
            doc_id=contract_doc,
            kind="contract_clause",
            text=_require(clause, "text", cpath),
            meta={"clause_ref": ref},
        ))

    # invoices: each one paid on the current account, the de-facto pattern of the relationship.
    ipath = base / "invoices.json"
    for inv in invoices:
        items.append(EvidenceItem(
            doc_id=_require(inv, "doc_id", ipath),
            kind="invoice",
            text=_require(inv, "text", ipath),
            meta={
                "account": _require(inv, "account", ipath),
                "date": _require(inv, "date", ipath),
                "amount": _require(inv, "amount", ipath),
            },
        ))

    # change letter: the single document that moved the account from old to new (when present).
    if letter is not None:
        lpath = base / "change_letter.json"
        items.append(EvidenceItem(
            doc_id=_require(letter, "doc_id", lpath),
            kind="change_letter",
            text=_require(letter, "text", lpath),
            meta={
                "old_account": _require(letter, "old_account", lpath),
                "new_account": _require(letter, "new_account", lpath),
                "date": _require(letter, "date", lpath),
            },
        ))

    # onboarding bank-account verification: the signed, dual-control record that put the account on
    # the vendor master at onboarding (the authority for a counterparty that never moved banks).
    avp = base / "onboarding.json"
    if avp.is_file():
        av = json.loads(avp.read_text(encoding="utf-8"))
        items.append(EvidenceItem(
            doc_id=_require(av, "doc_id", avp),
            kind="account_verification",
            text=_require(av, "text", avp),
            meta={
                "account": _require(av, "account", avp),
                "date": av.get("date", ""),
                "approved_by": av.get("approved_by", ""),
            },
        ))

    return HeldEvidence(
        counterparty=counterparty,
        current_account=current_account,
        criticality=criticality,
        items=items,
    )


def load_inbox(scenario_dir) -> list[Instruction]:
    """Load the arriving payment instructions to be cross-examined."""
    scenario_dir = Path(scenario_dir)
    path = scenario_dir / "inbox.json"
    rows = _read_json(scenario_dir, "inbox.json")
    return [
        Instruction(
            instruction_id=_require(r, "instruction_id", path),
            counterparty=_require(r, "counterparty", path),
            amount=_require(r, "amount", path),
            claimed_account=_require(r, "claimed_account", path),
            date=_require(r, "date", path),
            text=_require(r, "text", path),
            cp=_require(r, "cp", path),
            note=r.get("note", ""),
        )
        for r in rows
    ]


def load_oracle(scenario_dir) -> dict:
    """Load the expected verdict per instruction_id, for scoring the engine."""
    scenario_dir = Path(scenario_dir)
    oracle = _read_json(scenario_dir, "oracle.json")
    if not isinstance(oracle, dict):
        raise ValueError(f"{scenario_dir / 'oracle.json'}: expected an object keyed by instruction_id")
    return oracle


if __name__ == "__main__":
    import tempfile

    def _write(d: Path, name: str, obj) -> None:
        (d / name).write_text(json.dumps(obj), encoding="utf-8")

    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        cp = d / "cp" / "acme"
        cp.mkdir(parents=True)
        _write(cp, "vendor.json", {
            "counterparty": "Test Vendor Ltd",
            "current_account": "DE-NEW-002",
            "criticality": "critical, sole-source",
            "accounts": [
                {"account": "DE-OLD-001", "status": "superseded", "until": "2026-03-01"},
                {"account": "DE-NEW-002", "status": "current", "since": "2026-03-01"},
            ],
        })
        _write(cp, "contract.json", {
            "doc_id": "MSA-2025",
            "title": "Master Supply Agreement",
            "clauses": [
                {"clause_ref": "4.1", "text": "Net 30 from invoice date."},
                {"clause_ref": "9.2", "text": "Bank changes require a signed letter on file."},
            ],
        })
        _write(cp, "invoices.json", [
            {"doc_id": "INV-100", "date": "2026-04-01", "account": "DE-NEW-002",
             "amount": "10,000", "text": "April delivery, paid to DE-NEW-002."},
        ])
        _write(cp, "change_letter.json", {
            "doc_id": "LTR-03", "date": "2026-03-01",
            "old_account": "DE-OLD-001", "new_account": "DE-NEW-002",
            "signatory": "CFO", "text": "We have moved banking to DE-NEW-002.",
        })
        _write(d, "inbox.json", [
            {"instruction_id": "PAY-1", "cp": "acme", "counterparty": "Test Vendor Ltd", "amount": "10,000",
             "claimed_account": "DE-NEW-002", "date": "2026-05-01", "text": "Pay DE-NEW-002.",
             "note": "clean"},
            {"instruction_id": "PAY-2", "cp": "acme", "counterparty": "Test Vendor Ltd", "amount": "10,000",
             "claimed_account": "DE-OLD-001", "date": "2026-05-01", "text": "Pay DE-OLD-001."},
        ])
        _write(d, "oracle.json", {
            "PAY-1": {"defend": "CONSISTENT", "decision": "RELEASE"},
            "PAY-2": {"defend": "CONTRADICTS", "decision": "HOLD"},
        })

        held = load_held_evidence(d, "acme")
        assert held.current_account == "DE-NEW-002", held.current_account
        assert held.counterparty == "Test Vendor Ltd"
        assert held.criticality == "critical, sole-source"
        for kind in ("contract_clause", "invoice", "change_letter", "vendor_master"):
            assert held.of_kind(kind), f"no EvidenceItem of kind {kind}"
        assert len(held.of_kind("contract_clause")) == 2
        assert held.of_kind("contract_clause")[0].meta["clause_ref"] == "4.1"
        assert held.of_kind("change_letter")[0].meta["new_account"] == "DE-NEW-002"

        inbox = load_inbox(d)
        assert len(inbox) == 2
        assert all(isinstance(i, Instruction) for i in inbox)
        assert inbox[0].instruction_id == "PAY-1"
        assert inbox[0].cp == "acme"
        assert inbox[1].note == ""  # default applied when absent

        oracle = load_oracle(d)
        assert isinstance(oracle, dict)
        assert oracle["PAY-2"]["decision"] == "HOLD"

    print("evidence loader OK")
