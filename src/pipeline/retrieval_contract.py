"""SPEC-05 v1: shared bounded-retrieval contract constants + recall audit.

Both semantic paths (lexical_nlp via timeline_text_features, topical via
topical_similarity centroids) must cap candidates/outputs the same way.
Current production behavior is stricter than these caps (topical emits
top-3/entity), so adopting the contract changes no outputs today — it
gives both paths one auditable limit set and a recall measurement helper
to run before any ANN switch.
"""
from __future__ import annotations

CANDIDATE_K = 200
OUTPUT_N = 10


def cap_candidates(ids: list, k: int = CANDIDATE_K) -> list:
    return list(ids)[:k]


def cap_outputs(ids: list, n: int = OUTPUT_N) -> list:
    return list(ids)[:n]


def recall_at_k(gold_ids, retrieved_ids, k: int = OUTPUT_N) -> float:
    """Recall@k of retrieved ranking vs exact gold set (0.0 when gold empty)."""
    gold = set(gold_ids)
    if not gold:
        return 0.0
    topk = list(retrieved_ids)[:k]
    hits = len(gold.intersection(topk))
    return hits / len(gold)
