"""SPEC-05 v1: retrieval contract caps + recall helper."""
from src.pipeline.retrieval_contract import (
    CANDIDATE_K,
    OUTPUT_N,
    cap_candidates,
    cap_outputs,
    recall_at_k,
)


def test_caps_constants_and_slicing():
    assert CANDIDATE_K == 200 and OUTPUT_N == 10
    ids = list(range(500))
    assert len(cap_candidates(ids)) == 200
    assert len(cap_outputs(ids)) == 10
    assert cap_outputs(ids, 3) == [0, 1, 2]


def test_recall_at_k():
    assert recall_at_k(["a", "b", "c"], ["a", "x", "b"], k=3) == 2 / 3
    assert recall_at_k(["a", "b", "c"], ["a", "x", "b"], k=1) == 1 / 3
    assert recall_at_k([], ["a"]) == 0.0
    assert recall_at_k(["a"], []) == 0.0
