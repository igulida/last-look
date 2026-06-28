"""Rules-as-config: parse the contract's payment terms ONCE, cache, reuse until it changes.

The second genuine Document AI capability in Last Look (structured extraction on top of OCR).
A contract image is OCR'd and an LLM turns the prose into a structured `Terms` config; that config
is cached as JSON keyed by a content hash of the source. Every subsequent payment reuses the cached
config — we only re-extract when the contract bytes change (hash mismatch -> stale -> re-extract).
"Parse once, cache, invalidate on change."

  get_rules(scenario_dir, *, ocr=False, client=None, complete=None) -> (Terms, meta)

Honesty / fail-closed, mirroring ocr.py and judge.py:
  * `complete(system, user) -> json_string` is dependency-injected so the extract path is testable;
    when None the real Mistral caller is built (make_client + chat.complete on JUDGE_MODEL).
  * Live extract (ocr=True): any OCR / extraction / JSON-parse failure raises RuntimeError — the
    caller then falls back to the committed cache. We NEVER fabricate terms.
  * Offline (ocr=False): deterministic fallback via terms.parse_terms over the contract clauses.
    No network, no cache write. This is what the tests and the demo's offline mode use.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

try:  # package import, and run-as-script (PYTHONPATH=src python3 src/lastlook/rules.py)
    from ._mistral import JUDGE_MODEL, make_client
    from .models import EvidenceItem, HeldEvidence, Terms
    from .ocr import ocr_text
    from .terms import parse_terms
except ImportError:  # pragma: no cover
    from lastlook._mistral import JUDGE_MODEL, make_client
    from lastlook.models import EvidenceItem, HeldEvidence, Terms
    from lastlook.ocr import ocr_text
    from lastlook.terms import parse_terms


Complete = Callable[[str, str], str]


_EXTRACT_SYS = (
    "You are a contract terms extractor inside a bank's payment control. Read the supplied supplier "
    "contract text and extract the governing payment terms. Reply ONLY compact JSON: "
    '{"net_days": <int>, "late_fee_pct_month": <number or null>, '
    '"source_refs": [<clause refs the terms were read from>]}.'
    "\nRules:\n"
    "- net_days: the days the buyer has to pay an undisputed invoice in full (e.g. net 30 -> 30).\n"
    "- late_fee_pct_month: monthly interest on overdue amounts as a percent (e.g. 1.5). null if none.\n"
    '- source_refs: the clause refs (e.g. "4.1") the terms were read from, verbatim.\n'
    "- Extract ONLY what the text states. Do NOT invent a term that is not present; use null."
)


def _build_extract_user(contract_text: str) -> str:
    return (
        "CONTRACT TEXT (extract the payment terms from this):\n\n"
        f"{contract_text}\n\n"
        "Return the JSON contract."
    )


def _real_complete(system: str, user: str) -> str:
    client = make_client()
    r = client.chat.complete(
        model=JUDGE_MODEL,
        temperature=0,
        response_format={"type": "json_object"},
        messages=[{"role": "system", "content": system},
                  {"role": "user", "content": user}],
    )
    return r.choices[0].message.content


# --- helpers ----------------------------------------------------------------

def _as_int(v):
    return None if v is None else int(v)


def _as_float(v):
    return None if v is None else float(v)


def _content_hash(docs_dir: Path, cp_base: Path, doc_id: str) -> str:
    """sha256 (first 12 hex) of the contract image bytes if present, else of the contract.json text."""
    img = docs_dir / f"{doc_id}.png"
    data = img.read_bytes() if img.is_file() else (cp_base / "contract.json").read_bytes()
    return hashlib.sha256(data).hexdigest()[:12]


def _criticality(cp_base: Path) -> str:
    """Read criticality off the counterparty's vendor.json if present, else empty string."""
    vpath = cp_base / "vendor.json"
    if vpath.is_file():
        try:
            return json.loads(vpath.read_text(encoding="utf-8")).get("criticality", "")
        except Exception:
            return ""
    return ""


def _fallback_evidence(cp_base: Path, contract: dict) -> HeldEvidence:
    """A minimal HeldEvidence of contract_clause items, just enough to feed terms.parse_terms."""
    items = [
        EvidenceItem(
            doc_id=contract.get("doc_id", ""),
            kind="contract_clause",
            text=clause.get("text", ""),
            meta={"clause_ref": clause.get("clause_ref")},
        )
        for clause in contract.get("clauses", [])
    ]
    return HeldEvidence(
        counterparty="",          # unused by parse_terms
        current_account="",       # unused by parse_terms
        criticality=_criticality(cp_base),
        items=items,
    )


def _terms_from_obj(obj: dict, criticality: str) -> Terms:
    """Build a Terms from the LLM extraction JSON. Bad types raise (caught upstream -> fail-closed)."""
    return Terms(
        net_days=_as_int(obj.get("net_days")),
        late_fee_pct_month=_as_float(obj.get("late_fee_pct_month")),
        statutory_max_days=30,
        criticality=criticality,
        source_refs=[str(r) for r in (obj.get("source_refs") or [])],
    )


def _terms_to_cache(terms: Terms, source_hash: str, generated_at: str) -> dict:
    return {
        "net_days": terms.net_days,
        "late_fee_pct_month": terms.late_fee_pct_month,
        "statutory_max_days": terms.statutory_max_days,
        "criticality": terms.criticality,
        "source_refs": list(terms.source_refs),
        "source_hash": source_hash,
        "generated_at": generated_at,
    }


def _terms_from_cache(d: dict) -> Terms:
    return Terms(
        net_days=d.get("net_days"),
        late_fee_pct_month=d.get("late_fee_pct_month"),
        statutory_max_days=d.get("statutory_max_days", 30),
        criticality=d.get("criticality", ""),
        source_refs=list(d.get("source_refs") or []),
    )


def _extract_and_cache(docs_dir: Path, cp_base: Path, contract: dict, doc_id: str, source_hash: str,
                       cache_path: Path, client, complete: Complete | None) -> tuple[Terms, dict]:
    """OCR the contract image, LLM-extract the terms, write the cache. Fail-closed on any error."""
    complete = complete or _real_complete
    image = docs_dir / f"{doc_id}.png"
    contract_text = ocr_text(image, client=client)  # raises RuntimeError on OCR failure
    try:
        raw = complete(_EXTRACT_SYS, _build_extract_user(contract_text))
        obj = json.loads(raw)
        terms = _terms_from_obj(obj, _criticality(cp_base))
    except Exception as e:  # extraction / JSON / coercion — fail closed, never fabricate
        raise RuntimeError(f"rules extraction failed ({type(e).__name__}: {e})") from e

    generated_at = datetime.now(timezone.utc).isoformat()
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(_terms_to_cache(terms, source_hash, generated_at), indent=2),
        encoding="utf-8",
    )
    meta = {
        "contract_id": doc_id,
        "source_hash": source_hash,
        "cached": False,
        "extracted": True,
        "source_refs": list(terms.source_refs),
        "generated_at": generated_at,
    }
    return terms, meta


# --- public entry point -----------------------------------------------------

def get_rules(scenario_dir, cp: str, *, ocr: bool = False, client=None,
              complete: Complete | None = None) -> tuple[Terms, dict]:
    """Return the governing payment Terms for ONE counterparty's contract, plus provenance meta.

    Parse once, cache, reuse until the contract changes:
      * CACHE HIT — a valid cache (matching source_hash) is reused for ANY payment (ocr True or False).
      * CACHE MISS / STALE with ocr=True  — OCR + LLM-extract, write the cache. Fail-closed on error.
      * CACHE MISS / STALE with ocr=False — deterministic terms.parse_terms fallback; no network,
        no cache write.
    """
    scenario_dir = Path(scenario_dir)
    docs_dir = scenario_dir / "docs"
    cp_base = scenario_dir / "cp" / cp
    contract = json.loads((cp_base / "contract.json").read_text(encoding="utf-8"))
    doc_id = contract["doc_id"]
    source_hash = _content_hash(docs_dir, cp_base, doc_id)
    cache_path = cp_base / "cache" / f"rules.{doc_id}.json"

    # 1) CACHE HIT: stored config whose source_hash still matches the current contract bytes.
    if cache_path.is_file():
        try:
            stored = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            stored = None
        if stored is not None and stored.get("source_hash") == source_hash:
            terms = _terms_from_cache(stored)
            meta = {
                "contract_id": doc_id,
                "source_hash": source_hash,
                "cached": True,
                "extracted": True,
                "source_refs": list(terms.source_refs),
                "generated_at": stored.get("generated_at"),
            }
            return terms, meta

    # 2) CACHE MISS / STALE.
    if ocr:
        return _extract_and_cache(docs_dir, cp_base, contract, doc_id, source_hash,
                                  cache_path, client, complete)

    # offline deterministic fallback (no network, no cache write)
    terms = parse_terms(_fallback_evidence(cp_base, contract))
    meta = {
        "contract_id": doc_id,
        "source_hash": source_hash,
        "cached": False,
        "extracted": False,
        "fallback": True,
        "source_refs": list(terms.source_refs),
    }
    return terms, meta


if __name__ == "__main__":
    # Offline self-check — no key, no network. Exercises the deterministic fallback and the
    # cache round-trip + invalidation. The live extract path needs a real key, so it is skipped here.
    import tempfile

    HERE = Path(__file__).resolve()
    PAYMENT = HERE.parents[2] / "scenarios" / "payment"

    # (a) the REAL contract (the releasing counterparty, rhine) yields the right terms. Cache-tolerant:
    #     with no cache this is the deterministic fallback; once a run has baked the cache it is a hit.
    #     (b) below rigorously tests the fallback / cache-hit / invalidation logic in isolation.
    terms, meta = get_rules(PAYMENT, "rhine", ocr=False)
    assert terms.net_days == 30, terms.net_days
    assert terms.late_fee_pct_month == 1.5, terms.late_fee_pct_month
    assert terms.source_refs, terms.source_refs  # the clauses it read from

    # (b) cache round-trip + invalidation, fully offline in a temp scenario (no image -> hash off JSON).
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        cpd = d / "cp" / "t"
        cpd.mkdir(parents=True)
        contract = {
            "doc_id": "MSA-TEST-1",
            "title": "Test MSA",
            "clauses": [
                {"clause_ref": "4.1", "text": "Buyer shall pay within net 30 days of the invoice date."},
                {"clause_ref": "4.2", "text": "Unpaid amounts accrue interest at 1.5% per month from the due date."},
            ],
        }
        (cpd / "contract.json").write_text(json.dumps(contract), encoding="utf-8")

        # fallback first (no cache yet) -> gives us the current source_hash
        t_fb, m_fb = get_rules(d, "t", ocr=False)
        assert t_fb.net_days == 30 and m_fb["fallback"] is True, (t_fb, m_fb)
        assert m_fb["cached"] is False, m_fb

        # write a cache whose hash MATCHES, with distinctive terms (45) to prove it is the one read back
        cache_dir = cpd / "cache"
        cache_dir.mkdir()
        cache_file = cache_dir / "rules.MSA-TEST-1.json"
        cached_terms = Terms(net_days=45, late_fee_pct_month=2.0, statutory_max_days=30,
                             criticality="cached-crit", source_refs=["C.1"])
        cache_file.write_text(
            json.dumps(_terms_to_cache(cached_terms, m_fb["source_hash"], "2026-01-01T00:00:00+00:00")),
            encoding="utf-8",
        )

        t_hit, m_hit = get_rules(d, "t", ocr=False)
        assert m_hit["cached"] is True and m_hit["extracted"] is True, m_hit
        assert t_hit.net_days == 45 and t_hit.source_refs == ["C.1"], t_hit

        # invalidate: corrupt the stored hash -> stale -> fall back, do NOT reuse the cached 45
        cache_file.write_text(
            json.dumps(_terms_to_cache(cached_terms, "deadbeefdead", "2026-01-01T00:00:00+00:00")),
            encoding="utf-8",
        )
        t_stale, m_stale = get_rules(d, "t", ocr=False)
        assert m_stale["cached"] is False and m_stale.get("fallback") is True, m_stale
        assert t_stale.net_days == 30, t_stale  # back to the real parse, not the stale cache

    print("rules OK")
