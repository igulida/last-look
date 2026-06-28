"""Render the synthetic payment documents as PNG letters so Mistral OCR has real images to read.

Emits, into scenarios/payment/docs/:
  <instruction_id>.png   one per inbox instruction (a remittance / payment-instruction letter)
  <change_letter doc_id>.png   the bank-account-change letter

The image text carries the ACTUAL fixture content (the instruction/letter body verbatim, the
IBAN, the amount, the signatory) so OCR extraction is meaningful. Plain business letters on warm
off-white paper, dark ink, default-ish sans, wrapped text, generous margins. Legible, not fancy.

Run with the spike venv interpreter that has Pillow:
  PYTHONPATH=src ../../mistral-2026/.venv/bin/python scenarios/payment/render_docs.py
"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
DOCS = HERE / "docs"

W = 1000
MARGIN = 80
PAPER = (247, 243, 236)   # warm off-white paper
INK = (44, 40, 34)        # dark ink
MUTED = (96, 90, 80)      # meta / footer


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = (
        ["/System/Library/Fonts/Supplemental/Arial Bold.ttf"]
        if bold else
        ["/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Helvetica.ttc"]
    )
    for p in candidates:
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            continue
    return ImageFont.load_default()


F_TITLE = _font(34, True)
F_META = _font(18)
F_BODY = _font(20)
F_TAIL = _font(20, True)
F_FOOT = _font(14)

_SCRATCH = ImageDraw.Draw(Image.new("RGB", (W, 8)))


def _wrap(text: str, font: ImageFont.FreeTypeFont, max_w: int) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        words = para.split()
        if not words:
            lines.append("")
            continue
        cur = words[0]
        for word in words[1:]:
            trial = cur + " " + word
            if _SCRATCH.textlength(trial, font=font) <= max_w:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)
    return lines


def render_letter(path: Path, title: str, meta_lines: list[str], body: str,
                  tail_lines: list[str]) -> Path:
    """Render one plain business letter (header / body / tail / footer) to a PNG. Reused per doc."""
    usable = W - 2 * MARGIN
    ops: list[tuple[int, int, str, ImageFont.FreeTypeFont, tuple]] = []
    rules: list[int] = []

    y = MARGIN
    ops.append((MARGIN, y, title, F_TITLE, INK)); y += 50
    for line in meta_lines:
        ops.append((MARGIN, y, line, F_META, MUTED)); y += 28
    y += 12
    rules.append(y); y += 24
    for line in _wrap(body, F_BODY, usable):
        ops.append((MARGIN, y, line, F_BODY, INK)); y += 30
    y += 26
    for line in tail_lines:
        ops.append((MARGIN, y, line, F_TAIL, INK)); y += 32
    y += 34
    foot_y = y
    height = foot_y + 24 + MARGIN

    img = Image.new("RGB", (W, height), PAPER)
    d = ImageDraw.Draw(img)
    for x, yy, text, font, fill in ops:
        d.text((x, yy), text, font=font, fill=fill)
    for ry in rules:
        d.line((MARGIN, ry, W - MARGIN, ry), fill=MUTED, width=2)
    d.text((MARGIN, foot_y), "Synthetic, illustrative.", font=F_FOOT, fill=MUTED)

    DOCS.mkdir(parents=True, exist_ok=True)
    img.save(path)
    return path


def _load(rel: str):
    return json.loads((HERE / rel).read_text())


def main() -> None:
    expected: list[Path] = []
    inbox = _load("inbox.json")

    # Payment / remittance instruction letters (one per inbox instruction) ----
    for item in inbox:
        out = DOCS / f"{item['instruction_id']}.png"
        render_letter(
            out,
            title=item["counterparty"],
            meta_lines=[
                f"Date: {item['date']}",
                f"Payment instruction: {item['instruction_id']}",
                "Subject: Remittance instruction",
            ],
            body=item["text"],
            tail_lines=[
                f"Amount: EUR {item['amount']}",
                f"Pay to account (IBAN): {item['claimed_account']}",
            ],
        )
        expected.append(out)

    # Per counterparty: the change letter (if any), the contract, the latest invoice ----
    for cp in sorted({i["cp"] for i in inbox}):
        base = f"cp/{cp}"

        clp = HERE / base / "change_letter.json"
        if clp.is_file():
            cl = json.loads(clp.read_text())
            company = [p.strip() for p in cl["signatory"].split(",")][-1]
            out = DOCS / f"{cl['doc_id']}.png"
            render_letter(
                out,
                title=company,
                meta_lines=[f"Date: {cl['date']}", f"Document: {cl['doc_id']}",
                            "Subject: Bank account change"],
                body=cl["text"],
                tail_lines=[
                    f"Old account (IBAN): {cl['old_account']}",
                    f"New account (IBAN): {cl['new_account']}",
                    f"Signed: {cl['signatory']}",
                ],
            )
            expected.append(out)

        contract = _load(f"{base}/contract.json")
        body = "\n\n".join(f"{c['clause_ref']}  {c['text']}" for c in contract["clauses"])
        out = DOCS / f"{contract['doc_id']}.png"
        render_letter(
            out,
            title=contract.get("title", "Master Supply Agreement"),
            meta_lines=[f"Document: {contract['doc_id']}", "Subject: Payment terms"],
            body=body,
            tail_lines=[],
        )
        expected.append(out)

        # the onboarding bank-account verification — the authoritative account document the accounts
        # step OCRs for a counterparty that never moved banks (in place of any invoice).
        obp = HERE / base / "onboarding.json"
        if obp.is_file():
            ob = json.loads(obp.read_text())
            out = DOCS / f"{ob['doc_id']}.png"
            render_letter(
                out,
                title=_load(f"{base}/vendor.json")["counterparty"],
                meta_lines=[f"Date: {ob['date']}", f"Document: {ob['doc_id']}",
                            "Subject: Bank account verification and approval"],
                body=ob["text"],
                tail_lines=[
                    f"Approved account (IBAN): {ob['account']}",
                    ob.get("approved_by", ""),
                ],
            )
            expected.append(out)

    # Self-check -------------------------------------------------------------
    for p in expected:
        assert p.exists(), f"missing render: {p}"
        size = p.stat().st_size
        assert size > 3000, f"render too small ({size} bytes): {p}"

    print("render OK")
    for p in expected:
        print(f"  {p.relative_to(HERE)}  ({p.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
