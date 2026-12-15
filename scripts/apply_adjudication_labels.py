"""LLM adjudication of adjudication_queue_v1 (human labeling declined).

Transparent rule over the snapshot features (no other evidence exists for
these predecessor-DB pairs):
- email_match or whatsapp_phone present        -> label 1, confidence high
- username_exact + real_name_fuzzy present       -> label 1, confidence high
- username_exact only (+username_similar)        -> label 1, confidence medium
  (exact normalized handle across platforms; spot-check list for Bryan)
Rows are written with source=llm_adjudication_v1 — machine labels, NOT
human gold. Never merge into identity_human_v1.jsonl.

Usage:
    python scripts/apply_adjudication_labels.py QUEUE_JSONL OUT_JSONL
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def label_row(features: dict) -> tuple[int, str, str]:
    def present(key: str) -> bool:
        v = features.get(key)
        return isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0

    if present("email_match") or present("whatsapp_phone"):
        return 1, "high", "hard_contact_evidence"
    if present("username_exact") and present("real_name_fuzzy"):
        return 1, "high", "exact_handle_plus_name"
    if present("username_exact"):
        return 1, "medium", "exact_handle_only"
    return 0, "medium", "no_hard_evidence"


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    rows = [json.loads(l) for l in Path(argv[1]).read_text().splitlines() if l.strip()]
    out = []
    for r in rows:
        label, confidence, rationale = label_row(r.get("features") or {})
        out.append({
            **r,
            "label": label,
            "source": "llm_adjudication_v1",
            "confidence": confidence,
            "rationale": rationale,
        })
    Path(argv[2]).write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in out))
    hi = sum(1 for r in out if r["confidence"] == "high")
    print(f"labeled {len(out)} rows ({hi} high, {len(out) - hi} medium) -> {argv[2]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
