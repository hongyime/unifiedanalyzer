"""Mine identity gold/silver candidate pairs from an identity_labels CSV export.

SPEC-16 T1: human dashboard decisions (dashboard_merge/dashboard_dismiss) are
gold candidates; auto_positive_v1 rows are silver (auto-labeler, NOT gate
truth). Entity UUIDs in the source export may belong to a wiped DB; pairs are
preserved as feature+label training/eval rows with provenance recorded.

Usage:
    python scripts/build_gold_candidates.py LABELS_CSV OUT_DIR
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

HUMAN_SOURCES = {"dashboard_merge", "dashboard_dismiss"}


def _pair(row: dict) -> dict:
    a, b = sorted([row["entity_a"], row["entity_b"]])
    try:
        features = json.loads(row.get("features") or "{}")
    except (json.JSONDecodeError, TypeError):
        features = {}
    return {
        "entity_a": a,
        "entity_b": b,
        "label": int(row["label"]),
        "source": row.get("source", ""),
        "created_at": row.get("created_at", ""),
        "features": features if isinstance(features, dict) else {},
    }


def split_pairs(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Dedupe by unordered pair; human sources -> gold, the rest -> silver."""
    gold: dict[tuple[str, str], dict] = {}
    silver: dict[tuple[str, str], dict] = {}
    for row in rows:
        try:
            pair = _pair(row)
        except (KeyError, ValueError):
            continue
        key = (pair["entity_a"], pair["entity_b"])
        if pair["source"] in HUMAN_SOURCES:
            gold[key] = pair
        elif key not in gold:
            silver[key] = pair
    # A pair with any human decision is gold, never silver (even if auto rows exist).
    for key in gold:
        silver.pop(key, None)
    return sorted(gold.values(), key=lambda p: (p["entity_a"], p["entity_b"])), sorted(
        silver.values(), key=lambda p: (p["entity_a"], p["entity_b"])
    )


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    src, out_dir = Path(argv[1]), Path(argv[2])
    rows = list(csv.DictReader(src.open(newline="")))
    gold, silver = split_pairs(rows)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, data in (("identity_human_v1.jsonl", gold), ("identity_silver_auto_v1.jsonl", silver)):
        with (out_dir / name).open("w") as fh:
            for pair in data:
                fh.write(json.dumps(pair, sort_keys=True) + "\n")
        print(f"{name}: {len(data)} pairs ({sum(p['label'] for p in data)} positive)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
