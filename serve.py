#!/usr/bin/env python3
"""serve.py — dependency-free stdlib server for the Last Look demo.

NO FastAPI / uvicorn (not installed; we stay dependency-free like the Tie-Out chassis). Single port,
`http.server` only. It serves the static `web/` surface and runs the REAL engine one step at a time
behind `/api/step`. The read and approved-list steps are genuine, live Mistral round-trips made when the
user clicks them; nothing is replayed from a precomputed run. The one cached artefact is the
contract-terms config (rules.py), reused on later releases. No egress by construction except those calls.

The split the demo is built to show:
  * the MODEL only EXTRACTS — `read` (OCR + extract the instruction's data model) and `accounts`
    (OCR + extract the account facts off the held document, then write our own approved-accounts list).
  * plain CODE DECIDES — `check` (is the account on the approved list?), `decide`, `timing`, `cash`.

Fail-closed everywhere: any OCR / extraction failure returns a 503 and the step shows it, never a
fabricated result. A live extraction that comes back empty is treated as a failure, not a silent
fallback, so a green step always means the model genuinely produced the facts.

Run:
    PYTHONPATH=src <py> serve.py          # serve at http://127.0.0.1:8200
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
SCENARIOS = ROOT / "scenarios"
sys.path.insert(0, str(ROOT / "src"))

HOST = "127.0.0.1"
PORT = 8200
KNOWN_SCENARIOS = ("payment",)

MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# --------------------------------------------------------------------------- per-step live engine
# One click = one round-trip. Model steps (read, accounts, rules) make genuine Mistral calls; the rest
# is pure code. The client drives one step per click and carries the accumulating state forward.
def _instruction(scenario_dir, sid):
    from lastlook.evidence import load_inbox
    return next(i for i in load_inbox(scenario_dir) if i.instruction_id == sid)


def _chat(client):
    """An extractor `complete(system, user) -> json_string` bound to an existing client (no re-auth)."""
    from lastlook._mistral import JUDGE_MODEL

    def complete(system: str, user: str) -> str:
        r = client.chat.complete(
            model=JUDGE_MODEL, temperature=0, response_format={"type": "json_object"},
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        return r.choices[0].message.content
    return complete


def _account_doc(evidence):
    """The authoritative document for the approved account(s): a signed bank-change addendum, else the
    onboarding bank-account verification. NEVER an invoice (an inbound document is not an authority)."""
    cl = evidence.of_kind("change_letter")
    if cl:
        return cl[0].doc_id, "change_letter"
    av = evidence.of_kind("account_verification")
    if av:
        return av[0].doc_id, "account_verification"
    return None, None


def _held_summary(evidence):
    kinds: dict[str, list[str]] = {}
    for it in evidence.items:
        kinds.setdefault(it.kind, []).append(it.doc_id)
    return [{"kind": k, "count": len(ids), "doc_id": ids[0]} for k, ids in kinds.items()]


def run_step(req: dict) -> tuple[int, dict]:
    scenario = req.get("scenario", "payment")
    if scenario not in KNOWN_SCENARIOS:
        return 400, {"error": f"unknown scenario: {scenario}"}
    sid, step, state = req.get("instruction_id"), req.get("step"), (req.get("state") or {})
    scenario_dir = SCENARIOS / scenario
    docs = scenario_dir / "docs"
    try:
        from lastlook._mistral import make_client
        from lastlook.evidence import load_held_evidence
        from lastlook.ocr import ocr_text

        ins = _instruction(scenario_dir, sid)
        model_step = step in ("read", "accounts", "rules")
        client = make_client() if model_step else None  # fail-closed for model steps (raises w/o key)

        if step == "read":
            from lastlook.accounts import extract_instruction
            text = ocr_text(docs / f"{sid}.png", client=client)        # live OCR
            extracted = extract_instruction(text, complete=_chat(client))  # live LLM extraction
            if not extracted.get("claimed_account"):
                raise RuntimeError("extraction returned no account from the instruction")
            return 200, {"result": {"instruction_text": text, "extracted": extracted}}

        if step == "accounts":
            from lastlook.accounts import build_approved, extract_account_facts
            ev = load_held_evidence(scenario_dir, ins.cp)
            adoc, akind = _account_doc(ev)
            if adoc is None:
                raise RuntimeError("no account-establishing document on file for this counterparty")
            atext = ocr_text(docs / f"{adoc}.png", client=client)      # live OCR
            facts = extract_account_facts(atext, complete=_chat(client))   # live LLM extraction
            if not (facts.get("mentions_change") or facts.get("accounts")):
                raise RuntimeError("extraction returned no account facts from the held document")
            approved = build_approved(ev, facts=facts)
            return 200, {"result": {"approved": approved, "account_doc": adoc,
                                    "account_kind": akind, "held": _held_summary(ev)}}

        if step == "check":  # deterministic: is the claimed account on the approved list?
            from lastlook.accounts import check_account
            claimed = (state.get("extracted") or {}).get("claimed_account") or ins.claimed_account
            d = check_account(claimed, state.get("approved") or {"approved": [], "retired": []})
            c = d.contradiction
            return 200, {"result": {"defend": {
                "state": d.state.value, "confidence": d.confidence,
                "contradiction": None if not c else {
                    "conflicting_doc": c.conflicting_doc, "clause_ref": c.clause_ref,
                    "clause_text": c.clause_text, "why": c.why}}}}

        if step == "decide":  # deterministic
            from lastlook.verdict import DefendState, decide
            return 200, {"result": {"decision": decide(DefendState((state.get("defend") or {}).get("state"))).value}}

        if step == "rules":  # live OCR + extraction of the contract terms (cached after the first time)
            from lastlook.rules import get_rules
            terms, meta = get_rules(scenario_dir, ins.cp, ocr=True, client=client)
            return 200, {"result": {"rules": {
                "contract_id": meta.get("contract_id"), "cached": meta.get("cached"), "extracted": meta.get("extracted"),
                "net_days": terms.net_days, "late_fee_pct_month": terms.late_fee_pct_month,
                "criticality": terms.criticality, "source_refs": terms.source_refs}}}

        if step == "timing":  # deterministic
            from lastlook.models import Terms
            from lastlook.timing import compute_timing
            r = state.get("rules") or {}
            terms = Terms(net_days=r.get("net_days"), late_fee_pct_month=r.get("late_fee_pct_month"),
                          criticality=r.get("criticality", ""), source_refs=r.get("source_refs") or [])
            t = compute_timing(ins, terms)
            return 200, {"result": {"timing": {"release_date": t.release_date, "reason": t.reason,
                                               "basis": t.basis, "status": t.status}}}

        if step == "cash":  # deterministic
            if state.get("decision") == "RELEASE":
                rd = (state.get("timing") or {}).get("release_date") or "unscheduled"
                cash = {"amount": ins.amount, "status": "confirmed", "forward_book_note": f"booked as a planned outflow ({rd})"}
            else:
                cash = {"amount": ins.amount, "status": "pending", "forward_book_note": "pulled from the confirmed outflow total, pending resolution"}
            return 200, {"result": {"cash": cash}}

        return 400, {"error": f"unknown step: {step}"}
    except Exception as e:  # noqa: BLE001 — fail closed, never fabricate
        return 503, {"error": f"{type(e).__name__}: {e}", "fail_closed": True}


def finalize_run(req: dict) -> tuple[int, dict]:
    """Deterministic: score the finished verdicts against the oracle and roll the forward book."""
    scenario = req.get("scenario", "payment")
    if scenario not in KNOWN_SCENARIOS:
        return 400, {"error": f"unknown scenario: {scenario}"}
    from lastlook.evidence import load_oracle
    from lastlook.evalharness import compute_metrics
    from lastlook.forwardbook import build_forward_book
    from lastlook.verdict import ConsolidatedVerdict, Defend, DefendState, Decision, Timing, Cash
    verdicts = []
    for v in req.get("verdicts", []):
        verdicts.append(ConsolidatedVerdict(
            instruction_id=v["instruction_id"], counterparty=v.get("counterparty", ""),
            amount=v["amount"], claimed_account=v.get("claimed_account", ""),
            decision=Decision(v["decision"]), defend=Defend(DefendState(v["defend_state"]), v.get("confidence")),
            timing=Timing(release_date=v.get("release_date"), reason="", basis={}),
            cash=Cash(v["amount"], v["cash_status"], "")))
    oracle = load_oracle(SCENARIOS / scenario)
    return 200, {"metrics": compute_metrics(verdicts, oracle), "forward_book": build_forward_book(verdicts)}


def inbox_list(scenario: str = "payment") -> tuple[int, dict]:
    if scenario not in KNOWN_SCENARIOS:
        return 400, {"error": f"unknown scenario: {scenario}"}
    from lastlook._mistral import JUDGE_MODEL, OCR_MODEL
    from lastlook.evidence import load_inbox
    inbox = load_inbox(SCENARIOS / scenario)
    return 200, {
        "scenario": scenario, "llm_model": JUDGE_MODEL, "ocr_model": OCR_MODEL,
        "instructions": [{"instruction_id": i.instruction_id, "cp": i.cp, "counterparty": i.counterparty,
                          "amount": i.amount, "claimed_account": i.claimed_account, "date": i.date} for i in inbox],
    }


# --------------------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "LastLookStdlib/1.0"

    def log_message(self, fmt, *args):  # quieter, single-line
        sys.stderr.write("[serve] %s - %s\n" % (self.address_string(), fmt % args))

    # -- helpers ----------------------------------------------------------
    def _send_json(self, status: int, obj: dict):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path):
        if not path.is_file():
            self._send_json(404, {"error": f"not found: {path.name}"})
            return
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(path.suffix.lower(), "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _safe_under(self, base: Path, rel: str) -> Path | None:
        """Path-traversal guard: resolve rel under base and refuse anything that escapes base."""
        target = (base / rel.lstrip("/")).resolve()
        try:
            target.relative_to(base.resolve())
        except ValueError:
            return None
        return target

    # -- routing ----------------------------------------------------------
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        try:
            if path == "/" or path == "/index.html":
                self._send_file(WEB / "index.html")
                return

            if path == "/api/health":
                self._send_json(200, {"ok": True, "time": _now()})
                return

            if path == "/api/inbox":
                status, payload = inbox_list(qs.get("scenario", ["payment"])[0])
                self._send_json(status, payload)
                return

            # the actual document images OCR reads: /api/doc?scenario=&id= -> scenarios/<s>/docs/<id>.png
            if path == "/api/doc":
                sc = qs.get("scenario", ["payment"])[0]
                if sc not in KNOWN_SCENARIOS:
                    self._send_json(400, {"error": f"unknown scenario: {sc}"})
                    return
                target = self._safe_under(SCENARIOS / sc / "docs", f"{qs.get('id', [''])[0]}.png")
                if target is None:
                    self._send_json(403, {"error": "forbidden"})
                else:
                    self._send_file(target)
                return

            # static web/ files (app.js, styles.css, ...)
            target = self._safe_under(WEB, path)
            if target is None:
                self._send_json(403, {"error": "forbidden"})
                return
            self._send_file(target)
        except BrokenPipeError:
            pass
        except Exception as e:  # noqa: BLE001 — never crash the server on one bad request
            traceback.print_exc()
            try:
                self._send_json(500, {"error": f"{type(e).__name__}: {e}"})
            except Exception:
                pass

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception as e:  # noqa: BLE001
            self._send_json(400, {"error": f"bad request body: {e}"})
            return
        try:
            if parsed.path == "/api/step":
                status, payload = run_step(body)
                self._send_json(status, payload)
                return
            if parsed.path == "/api/finalize":
                status, payload = finalize_run(body)
                self._send_json(status, payload)
                return
            self._send_json(404, {"error": f"not found: {parsed.path}"})
        except BrokenPipeError:
            pass
        except Exception as e:  # noqa: BLE001 — never crash on one bad request
            traceback.print_exc()
            try:
                self._send_json(500, {"error": f"{type(e).__name__}: {e}"})
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="serve.py", description="Last Look demo server (stdlib, no deps)")
    # Cloud Run (and most PaaS) inject PORT and expect the app to bind 0.0.0.0:$PORT; honour it.
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", PORT)))
    ap.add_argument("--host", default=os.environ.get("HOST", HOST))
    args = ap.parse_args(argv)

    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[serve] Last Look demo on http://{args.host}:{args.port}  (Ctrl-C to stop)")
    print("[serve] read + approved-list steps are live Mistral calls; contract terms cached after first parse; fail-closed")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[serve] stopped")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
