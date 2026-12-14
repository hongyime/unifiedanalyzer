"""SPEC-14 spike: trust packet build/verify (tamper fails closed)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "build_trust_packet",
    Path(__file__).resolve().parents[1] / "scripts" / "build_trust_packet.py",
)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)


def test_build_and_verify_roundtrip():
    packet = mod.build_packet({"kind": "test", "counts": {"entities": 3}})
    assert packet["packet_sha256"]
    assert mod.verify_packet(packet) is True


def test_tampered_packet_fails_verify():
    packet = mod.build_packet({"kind": "test", "counts": {"entities": 3}})
    packet["counts"]["entities"] = 999
    assert mod.verify_packet(packet) is False
    assert mod.verify_packet({"kind": "no-hash"}) is False
