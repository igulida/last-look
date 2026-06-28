"""Mistral OCR ingest for Last Look — plain text out, fail-closed.

Cloned minimally from the Tie-Out chassis (src/tieout/ocr.py). Last Look only needs the
raw text OCR read off a payment instruction image, so we drop Tie-Out's certificate-specific
figure parsing / structured annotation and just return the concatenated page markdown.

Honesty rules baked in:
  * Real `client.ocr.process(model="mistral-ocr-latest", ...)` only (the proven spike call).
  * Fail-closed: any error from the API raises a RuntimeError — we never return fabricated text
    nor empty text pretending success. The caller handles the fallback.
  * The injected `client` is only for tests; the real path uses the live Mistral OCR.
"""
from __future__ import annotations
import base64
from pathlib import Path

try:
    from ._mistral import OCR_MODEL, make_client
except ImportError:  # run directly as a script: PYTHONPATH=src python3 src/lastlook/ocr.py
    from lastlook._mistral import OCR_MODEL, make_client


def _to_data_url(image: bytes | str | Path) -> str:
    if isinstance(image, (str, Path)):
        data = Path(image).read_bytes()
    else:
        data = image
    return "data:image/png;base64," + base64.b64encode(data).decode()


def ocr_text(image: bytes | str | Path, *, client=None) -> str:
    """Run OCR on an image (path or bytes) and return the markdown text across all pages.

    Fail-closed: any exception from the API is re-raised as RuntimeError with a clear message.
    We never return fabricated or empty-pretending-success text — the caller decides the fallback.
    """
    try:
        client = client or make_client()
        resp = client.ocr.process(
            model=OCR_MODEL,
            document={"type": "image_url", "image_url": _to_data_url(image)},
        )
    except Exception as e:  # network / auth / API — fail closed, honestly
        raise RuntimeError(f"OCR failed ({type(e).__name__}: {e})") from e

    pages = resp.pages or []
    return "\n".join((p.markdown or "") for p in pages)


if __name__ == "__main__":
    # Offline self-check — no key, no network. Inject fake clients to exercise both paths.
    class _Page:
        def __init__(self, markdown):
            self.markdown = markdown

    class _Resp:
        def __init__(self, pages):
            self.pages = pages

    class _FakeOcr:
        def process(self, **kwargs):
            return _Resp([_Page("Pay EUR 2,400,000 to NL18 RABO 0123 4567 89")])

    class _FakeClient:
        ocr = _FakeOcr()

    text = ocr_text(b"fakebytes", client=_FakeClient())
    assert "NL18 RABO" in text, f"expected OCR text, got: {text!r}"

    class _RaisingOcr:
        def process(self, **kwargs):
            raise ValueError("boom")

    class _RaisingClient:
        ocr = _RaisingOcr()

    raised = False
    try:
        ocr_text(b"fakebytes", client=_RaisingClient())
    except RuntimeError:
        raised = True
    assert raised, "expected ocr_text to raise RuntimeError on API failure"

    print("ocr OK")
