"""SPEC-02: build the dual-review adjudication queue from silver pairs.

Picks an evenly spaced deterministic sample of silver (auto_positive_v1)
pairs that are NOT already human-labeled, emitting them with label=null
for Bryan/second-reviewer adjudication toward the 200-pair gold target.
Human labels already in identity_human_v1.jsonl seed the first 92.

Usage:
    python scripts/build_adjudication_queue.py SILVER_JSONL HUMAN_JSONL OUT_JSONL [N=108]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def build_queue(silver_rows: list[dict], human_rows: list[dict], n: int = 108) -> list[dict]:
    human_pairs = {(r["entity_a"], r["entity_b"]) for r in human_rows}
    candidates = [
        r for r in silver_rows
        if (r["entity_a"], r["entity_b"]) not in human_pairs
    ]
    candidates.sort(key=lambda r: (r["entity_a"], r["entity_b"]))
    if n <= 0 or not candidates:
        return []
    if len(candidates) <= n:
        picked = candidates
    else:
        step = len(candidates) / n
        picked = [candidates[int(i * step)] for i in range(n)]
    return [
        {
            "entity_a": r["entity_a"],
            "entity_b": r["entity_b"],
            "label": None,
            "source": "adjudication_queue_v1",
            "created_at": r.get("created_at", ""),
            "features": r.get("features") or {},
        }
        for r in picked
    ]


def main(argv: list[str]) -> int:
    if len(argv) not in (4, 5):
        print(__doc__)
        return 2
    silver = [json.loads(l) for l in Path(argv[1]).read_text().splitlines() if l.strip()]
    human = [json.loads(l) for l in Path(argv[2]).read_text().splitlines() if l.strip()]
    n = int(argv[4]) if len(argv) == 5 else 108
    queue = build_queue(silver, human, n)
    Path(argv[3]).write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in queue))
    print(f"adjudication queue: {len(queue)} pairs -> {argv[3]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
