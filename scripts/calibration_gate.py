"""SPEC-02 v1: calibration gate baseline report over a gold corpus.

Computes precision/recall of the current hard-evidence rule (predict same
person iff any hard feature is present) on identity_human_v1. This records
the baseline a future calibrated model must beat by >=2pts held-out
precision at recall -1pt (see specs SPEC-02). It never swaps models.

Usage:
    python scripts/calibration_gate.py GOLD_JSONL REPORT_JSON
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HARD_FEATURES = ("username_exact", "phone_match", "whatsapp_phone", "cross_platform_link")


def predict(features: dict) -> int:
    for key in HARD_FEATURES:
        value = features.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return 1
    return 0


def evaluate(rows: list[dict]) -> dict:
    tp = fp = fn = tn = 0
    for row in rows:
        y = int(row.get("label", 0))
        p = predict(row.get("features") or {})
        if p and y:
            tp += 1
        elif p and not y:
            fp += 1
        elif not p and y:
            fn += 1
        else:
            tn += 1
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    return {
        "n": tp + fp + fn + tn,
        "positives": tp + fn,
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
    }


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    gold_path, out_path = Path(argv[1]), Path(argv[2])
    rows = [json.loads(line) for line in gold_path.read_text().splitlines() if line.strip()]
    report = {
        "corpus": str(gold_path),
        "rule": f"any of {list(HARD_FEATURES)} > 0",
        "metrics": evaluate(rows),
        "verdict": "baseline_recorded",
        "note": "Calibrated model ships only if held-out precision >= baseline + 0.02 at recall >= baseline - 0.01 (SPEC-02).",
    }
    out_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
