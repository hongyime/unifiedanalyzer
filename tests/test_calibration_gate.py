"""SPEC-02 v1: calibration gate baseline metrics over a gold corpus."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "calibration_gate",
    Path(__file__).resolve().parents[1] / "scripts" / "calibration_gate.py",
)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)


def test_predict_hard_features_only():
    assert mod.predict({"username_exact": 1}) == 1
    assert mod.predict({"phone_match": 0.5}) == 1
    assert mod.predict({"username_similar": 0.99}) == 0
    assert mod.predict({}) == 0


def test_evaluate_metrics(tmp_path):
    rows = [
        {"label": 1, "features": {"username_exact": 1}},   # tp
        {"label": 1, "features": {"username_similar": 0.9}},  # fn
        {"label": 0, "features": {"phone_match": 1}},      # fp
        {"label": 0, "features": {}},                       # tn
    ]
    m = mod.evaluate(rows)
    assert (m["tp"], m["fp"], m["fn"], m["tn"]) == (1, 1, 1, 1)
    assert m["precision"] == 0.5 and m["recall"] == 0.5


def test_main_writes_report(tmp_path):
    gold = tmp_path / "gold.jsonl"
    out = tmp_path / "report.json"
    gold.write_text(
        "\n".join(json.dumps({"label": 1, "features": {"username_exact": 1}}) for _ in range(2))
        + "\n"
    )
    assert mod.main(["calibration_gate", str(gold), str(out)]) == 0
    report = json.loads(out.read_text())
    assert report["metrics"]["n"] == 2
    assert report["metrics"]["precision"] == 1.0
    assert report["verdict"] == "baseline_recorded"
