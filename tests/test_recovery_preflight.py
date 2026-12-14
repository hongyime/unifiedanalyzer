"""SPEC-13: restore preflight (archive manifest + disk/RAM refusal)."""
from __future__ import annotations

import hashlib

from src.pipeline.recovery_drill import archive_manifest, check_restore_preflight


def test_archive_manifest_hash_and_size(tmp_path):
    f = tmp_path / "backup.dump"
    data = b"dump-bytes" * 1000
    f.write_bytes(data)
    m = archive_manifest(f)
    assert m["bytes"] == len(data)
    assert m["sha256"] == hashlib.sha256(data).hexdigest()


def test_preflight_ok_disk_short_ram_short_missing(tmp_path):
    f = tmp_path / "backup.dump"
    f.write_bytes(b"x" * 1024)
    ok = check_restore_preflight(
        f, required_ram_bytes=1024, free_disk_bytes=10**9, free_ram_bytes=10**9
    )
    assert ok["ok"] is True and ok["reasons"] == []
    assert ok["manifest"]["bytes"] == 1024

    disk = check_restore_preflight(
        f, required_ram_bytes=1024, free_disk_bytes=100, free_ram_bytes=10**9
    )
    assert disk["ok"] is False
    assert any("insufficient disk" in r for r in disk["reasons"])

    ram = check_restore_preflight(
        f, required_ram_bytes=10**12, free_disk_bytes=10**9, free_ram_bytes=100
    )
    assert ram["ok"] is False
    assert any("insufficient RAM" in r for r in ram["reasons"])

    missing = check_restore_preflight(
        tmp_path / "nope.dump", required_ram_bytes=1,
        free_disk_bytes=10**9, free_ram_bytes=10**9,
    )
    assert missing["ok"] is False
    assert missing["manifest"] is None
