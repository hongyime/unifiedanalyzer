"""SPEC-14: replayable trust packet CLI (thin wrapper over src.pipeline.trust_packet).

Usage (inside scheduler/analyzer container, src bind-mounted):
    python3 build_trust_packet.py GOLD_DIR BACKUP_DIR OUT_JSON
Scheduler automation: daily tick in src/scheduler/scheduler.py (03:00Z
default, TRUST_PACKET_ENABLED env, default on).
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from src.pipeline.trust_packet import (  # noqa: F401  (re-exported for tests)
    _sha256_file,
    build_packet,
    verify_packet,
    write_trust_packet,
)


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print(__doc__)
        return 2
    gold_dir, backup_dir, out_path = Path(argv[1]), Path(argv[2]), Path(argv[3])

    async def _run() -> dict:
        from src.db.connection import close_pools, get_analyzer_pool, init_pools

        await init_pools(apply_schema_ddl=False)
        try:
            pool = get_analyzer_pool()
            async with pool.acquire() as conn:
                return await write_trust_packet(
                    conn, gold_dir=gold_dir, backup_dir=backup_dir, out_path=out_path
                )
        finally:
            await close_pools()

    packet = asyncio.run(_run())
    print(f"trust packet -> {out_path} sha256={packet['packet_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
