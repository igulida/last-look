"""Mistral key/client helpers. Real API only, no mock fallbacks (honesty rule).

Cloned from the Tie-Out chassis. `load_key` checks the env var first, then known .env files. We never
embed a key.
"""
from __future__ import annotations
import os
from pathlib import Path

# Model choices, centralised. medium for the judge (the Tie-Out spike showed small is too literal).
OCR_MODEL = "mistral-ocr-latest"
JUDGE_MODEL = "mistral-medium-latest"


def _candidate_env_files() -> list[Path]:
    here = Path(__file__).resolve()
    repo_root = here.parents[2]            # .../last-look
    demos = here.parents[3]                # .../demos
    return [
        repo_root / ".env",
        demos / "tie-out" / ".env",                 # reuse the sibling key if present
        demos / "mistral-continuity-search" / ".env",
        repo_root.parents[1] / "mistral-2026" / ".env",
    ]


def load_key() -> str | None:
    if os.environ.get("MISTRAL_API_KEY"):
        return os.environ["MISTRAL_API_KEY"]
    for env in _candidate_env_files():
        try:
            if env.exists():
                for line in env.read_text().splitlines():
                    if line.startswith("MISTRAL_API_KEY="):
                        return line.split("=", 1)[1].strip().strip('"').strip("'")
        except OSError:
            continue
    return None


def make_client(key: str | None = None):
    """Return a live Mistral client, or raise if no key (fail-closed; never a stub)."""
    from mistralai import Mistral
    key = key or load_key()
    if not key:
        raise RuntimeError("No MISTRAL_API_KEY found (env or .env). Last Look runs on the real API only.")
    return Mistral(api_key=key)
