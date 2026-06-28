"""
Shared engine types and the scenario fixture shape. This is the single source of truth the defend
facet is built against: the fixture writer, the evidence loader, the judge, and the pipeline all key
off these types so their work composes.

Fixture shape, under scenarios/<name>/ as JSON. Each counterparty's held corpus lives in its own
folder cp/<cp>/ (so the inbox can name two different counterparties, one that releases and one that
holds). Document images are shared in docs/, keyed by doc_id.

  cp/<cp>/vendor.json
    { "counterparty": str,
      "current_account": str,            # the account the relationship uses NOW
      "criticality": str,                # plain words, e.g. "critical, sole-source vessel bunkering"
      "accounts": [ { "account": str, "status": "current"|"superseded", "since"|"until": "YYYY-MM-DD" } ] }

  cp/<cp>/contract.json
    { "doc_id": str, "title": str,
      "clauses": [ { "clause_ref": str, "text": str } ] }   # net terms, late fee, bank-change rule

  cp/<cp>/invoices.json
    [ { "doc_id": str, "date": "YYYY-MM-DD", "account": str, "amount": str, "text": str } ]   # all on current_account

  cp/<cp>/change_letter.json   (optional — a counterparty that never moved banks has none)
    { "doc_id": str, "date": "YYYY-MM-DD", "old_account": str, "new_account": str,
      "signatory": str, "text": str }

  inbox.json   (top level — the run, naming each counterparty by its cp key)
    [ { "instruction_id": str, "cp": str, "counterparty": str, "amount": str, "claimed_account": str,
        "date": "YYYY-MM-DD", "text": str, "note": str } ]   # one clean (claimed==current), one stale (claimed==superseded)

  oracle.json
    { "<instruction_id>": { "defend": "CONSISTENT"|"CONTRADICTS"|"INSUFFICIENT_EVIDENCE",
                            "decision": "RELEASE"|"HOLD"|"CALLBACK" } }
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Instruction:
    """A single outbound payment instruction arriving as a document."""
    instruction_id: str
    counterparty: str
    amount: str
    claimed_account: str      # the account THIS instruction says to pay
    date: str
    text: str                 # the readable instruction content (what OCR yields)
    cp: str = ""              # counterparty key -> scenarios/<name>/cp/<cp>/ (the held corpus)
    note: str = ""            # fixture-only label, not shown as evidence


@dataclass(frozen=True)
class EvidenceItem:
    """One document we already hold about the counterparty, that the judge can cite."""
    doc_id: str
    kind: str                 # "change_letter" | "invoice" | "contract_clause" | "vendor_master"
    text: str                 # the readable content the judge reasons over
    meta: dict[str, Any] = field(default_factory=dict)   # structured extras: account, date, clause_ref


@dataclass(frozen=True)
class HeldEvidence:
    """Everything we hold about one counterparty, the corpus the instruction is cross-examined against."""
    counterparty: str
    current_account: str
    criticality: str
    items: list[EvidenceItem] = field(default_factory=list)

    def of_kind(self, kind: str) -> list[EvidenceItem]:
        return [it for it in self.items if it.kind == kind]


@dataclass(frozen=True)
class Terms:
    """The governing payment terms, read off the contract. Illustrative; productionising means LLM
    extraction per contract, here we parse the known clause text deterministically."""
    net_days: int | None                 # e.g. 30
    late_fee_pct_month: float | None     # e.g. 1.5, the penalty for paying past the due date
    statutory_max_days: int | None = 30  # EU Late Payment Directive default, illustrative
    criticality: str = ""
    source_refs: list[str] = field(default_factory=list)   # the clause_refs the terms were read from
