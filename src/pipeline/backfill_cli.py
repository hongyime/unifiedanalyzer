"""Backfill subcommand bodies extracted from src/main.py (T05).

Each function takes the argparse namespace and runs its loop to
completion (same behavior as the former inline branches in main()).
"""

import asyncio
import json
import logging

logger = logging.getLogger("unifiedanalyzer")


def run_text_features_backfill(args):
    import time
    import signal
    import traceback
    from src.db.connection import init_pools, close_pools
    from src.pipeline.timeline_text_features import build_timeline_text_features

    stop_flag = {"stop": False}

    def _handle_sig(signum, frame):
        logger.warning("text-features-backfill: received signal %d, will exit after current batch", signum)
        stop_flag["stop"] = True

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _handle_sig)
        except (OSError, ValueError):
            pass

    async def _run():
        await init_pools(apply_schema_ddl=False)
        try:
            total = 0
            iters = 0
            fail_streak = 0
            start = time.monotonic()
            logger.info(
                "text-features-backfill: starting batch_size=%d max_batches=%s",
                args.batch_size, args.max_batches)
            while not stop_flag["stop"]:
                if args.max_batches is not None and iters >= args.max_batches:
                    logger.info("text-features-backfill: reached --max-batches=%d, stopping", args.max_batches)
                    break
                t0 = time.monotonic()
                try:
                    stats = await build_timeline_text_features(
                        batch_size=args.batch_size,
                        max_events=args.batch_size,
                    )
                    elapsed = time.monotonic() - t0
                    processed = int(stats.get("processed", 0) or 0)
                    written = int(stats.get("inserted", 0) or 0)
                    if processed == 0:
                        logger.info(
                            "text-features-backfill: DRAINED. total=%d iters=%d wall=%.1fs",
                            total, iters, time.monotonic() - start)
                        break
                    total += written
                    iters += 1
                    fail_streak = 0
                    logger.info(
                        "text-features-backfill: iter=%d scanned=%d written=%d cumulative_written=%d batch_wall=%.1fs",
                        iters, processed, written, total, elapsed)
                    if args.sleep_between > 0:
                        await asyncio.sleep(args.sleep_between)
                    continue
                except KeyboardInterrupt:
                    raise
                except Exception as e:
                    fail_streak += 1
                    elapsed = time.monotonic() - t0
                    logger.error(
                        "text-features-backfill: iter FAILED after %.1fs (streak=%d) %s: %s\n%s",
                        elapsed, fail_streak, type(e).__name__, e,
                        traceback.format_exc())
                if fail_streak >= args.max_consecutive_failures:
                    logger.error(
                        "text-features-backfill: %d consecutive failures, giving up. total=%d iters=%d wall=%.1fs",
                        fail_streak, total, iters, time.monotonic() - start)
                    break
                if fail_streak > 0:
                    await asyncio.sleep(args.fail_backoff)
            logger.info(
                "text-features-backfill: exit. total_written=%d iters=%d wall=%.1fs stop_flag=%s",
                total, iters, time.monotonic() - start, stop_flag["stop"])
        finally:
            await close_pools()

    asyncio.run(_run())


def run_sentiment_backfill(args):
    import time
    from src.db.connection import init_pools, close_pools
    from src.pipeline.sentiment_emotion import enrich_timeline_sentiment

    async def _run():
        await init_pools(apply_schema_ddl=False)
        try:
            total = 0
            iters = 0
            start = time.monotonic()
            while args.max_batches is None or iters < args.max_batches:
                stats = await enrich_timeline_sentiment(
                    batch_size=args.batch_size,
                    max_events=args.batch_size,
                )
                processed = int(stats.get("processed", 0) or 0)
                updated = int(stats.get("updated", 0) or 0)
                if processed == 0:
                    break
                total += updated
                iters += 1
                logger.info("sentiment-backfill: iter=%d processed=%d updated=%d total=%d",
                            iters, processed, updated, total)
                if args.sleep_between > 0:
                    await asyncio.sleep(args.sleep_between)
            logger.info("sentiment-backfill: exit total_updated=%d iters=%d wall=%.1fs",
                        total, iters, time.monotonic() - start)
        finally:
            await close_pools()

    asyncio.run(_run())


def run_language_backfill(args):
    from src.db.connection import init_pools, close_pools
    from src.pipeline.language_id import backfill_language_profiles

    async def _run():
        await init_pools(apply_schema_ddl=False)
        try:
            totals = {"processed": 0, "written": 0, "skipped_non_linguistic": 0, "by_language": {}}
            iters = 0
            while args.max_batches is None or iters < args.max_batches:
                stats = await backfill_language_profiles(
                    batch_size=args.batch_size,
                    max_events=args.batch_size,
                    source=args.source,
                    language=args.language,
                    dry_run=args.dry_run,
                )
                if int(stats.get("processed", 0) or 0) == 0:
                    break
                totals["processed"] += int(stats.get("processed", 0) or 0)
                totals["written"] += int(stats.get("written", 0) or 0)
                totals["skipped_non_linguistic"] += int(stats.get("skipped_non_linguistic", 0) or 0)
                for lang, count in (stats.get("by_language") or {}).items():
                    totals["by_language"][lang] = totals["by_language"].get(lang, 0) + int(count)
                iters += 1
                if args.dry_run:
                    break
            totals["batches"] = iters
            if args.json:
                print(json.dumps(totals, indent=2, sort_keys=True))
            else:
                logger.info("language-backfill: %s", totals)
        finally:
            await close_pools()

    asyncio.run(_run())


def run_translation_backfill(args):
    from src.db.connection import init_pools, close_pools
    from src.pipeline.translation_worker import run_translation_backfill

    async def _run():
        await init_pools(apply_schema_ddl=False)
        try:
            totals = {"processed": 0, "written": 0, "translated": 0, "skipped": 0, "failed": 0, "by_status": {}}
            iters = 0
            while args.max_batches is None or iters < args.max_batches:
                stats = await run_translation_backfill(
                    batch_size=args.batch_size,
                    max_events=args.batch_size,
                    target_language=args.target_language,
                    source=args.source,
                    language=args.language,
                    dry_run=args.dry_run,
                )
                if int(stats.get("processed", 0) or 0) == 0:
                    break
                for key in ("processed", "written", "translated", "skipped", "failed"):
                    totals[key] += int(stats.get(key, 0) or 0)
                for status, count in (stats.get("by_status") or {}).items():
                    totals["by_status"][status] = totals["by_status"].get(status, 0) + int(count)
                iters += 1
                if args.dry_run:
                    break
            totals["batches"] = iters
            if args.json:
                print(json.dumps(totals, indent=2, sort_keys=True))
            else:
                logger.info("translation-backfill: %s", totals)
        finally:
            await close_pools()

    asyncio.run(_run())


def run_embed_backfill(args):
            # Axis-1 MVP: drive timeline_embeddings from 0 -> 6.28M. Loop until
            # a batch returns processed=0. Per-batch progress + memory + pool
            # telemetry is logged so a stall leaves a clear signature. Per-iter
            # try/except means a bad batch backs off + retries rather than
            # killing the whole loop (which used to happen silently and drop
            # progress on the floor).
            import time
            import signal
            import traceback
            from src.db.connection import init_pools, close_pools, get_analyzer_pool
            from src.pipeline.timeline_embedder import embed_new_timeline_events

            # Optional rotating file logger for long-running backfills. When set,
            # this becomes the SOLE handler on the root logger (basicConfig's
            # default StreamHandler is removed) so each log line writes exactly
            # once. Under the docker/embed-backfill-loop.sh wrapper, python's
            # stdout is redirected to a sidecar .stdout file, and this file
            # handler owns the primary structured log.
            if args.log_file:
                try:
                    from logging.handlers import RotatingFileHandler
                    fh = RotatingFileHandler(args.log_file, maxBytes=50 * 1024 * 1024,
                                             backupCount=3, encoding="utf-8")
                    fh.setFormatter(logging.Formatter(
                        "%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
                    root = logging.getLogger()
                    # Drop basicConfig's StreamHandler so we don't emit each record
                    # twice (once to stdout that the wrapper appends, once here).
                    for h in list(root.handlers):
                        if isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler):
                            root.removeHandler(h)
                    root.addHandler(fh)
                    logger.info("embed-backfill: file logger attached at %s (sole handler)",
                                args.log_file)
                except Exception:
                    logger.exception("embed-backfill: could not attach file logger; continuing on stdout")

            # SIGTERM/SIGINT: set a flag; the loop exits at the next iteration
            # boundary. Prevents mid-batch state loss (an interrupted commit
            # would rollback the batch cleanly).
            stop_flag = {"stop": False}
            def _handle_sig(signum, frame):
                logger.warning("embed-backfill: received signal %d, will exit after current batch", signum)
                stop_flag["stop"] = True
            for sig in (signal.SIGTERM, signal.SIGINT):
                try:
                    signal.signal(sig, _handle_sig)
                except (OSError, ValueError):
                    pass  # non-main thread or platform-unsupported

            def _mem_mb() -> float:
                try:
                    import resource
                    # ru_maxrss on Linux is KB, on macOS is bytes. Container -> Linux.
                    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
                except Exception:
                    return -1.0

            async def _pool_state() -> str:
                try:
                    pool = get_analyzer_pool()
                    return f"size={pool.get_size()} idle={pool.get_idle_size()} max={pool.get_max_size()}"
                except Exception:
                    return "unknown"

            async def _run():
                await init_pools()
                try:
                    total = 0
                    iters = 0
                    fail_streak = 0
                    start = time.monotonic()
                    logger.info(
                        "embed-backfill: starting batch_size=%d max_batches=%s sleep=%.1fs "
                        "fail_backoff=%.1fs max_consec_fail=%d",
                        args.batch_size, args.max_batches, args.sleep_between,
                        args.fail_backoff, args.max_consecutive_failures)
                    while not stop_flag["stop"]:
                        if args.max_batches is not None and iters >= args.max_batches:
                            logger.info("embed-backfill: reached --max-batches=%d, stopping", args.max_batches)
                            break
                        t0 = time.monotonic()
                        try:
                            stats = await embed_new_timeline_events(
                                batch_size=args.batch_size,
                                max_events=args.batch_size,
                            )
                            elapsed = time.monotonic() - t0
                            pool_state = await _pool_state()
                            if stats.get("skipped"):
                                logger.warning(
                                    "embed-backfill: phase skipped: %s (mem=%.0fMB pool=%s)",
                                    stats, _mem_mb(), pool_state)
                                fail_streak += 1
                            else:
                                processed = int(stats.get("processed", 0) or 0)
                                if processed == 0:
                                    logger.info(
                                        "embed-backfill: DRAINED. total=%d iters=%d "
                                        "wall=%.1fs mem=%.0fMB pool=%s",
                                        total, iters, time.monotonic() - start,
                                        _mem_mb(), pool_state)
                                    break
                                total += processed
                                iters += 1
                                fail_streak = 0
                                rate = processed / max(elapsed, 0.001)
                                logger.info(
                                    "embed-backfill: iter=%d processed=%d cumulative=%d "
                                    "batch_wall=%.1fs rate=%.1fev/s mem=%.0fMB pool=%s",
                                    iters, processed, total, elapsed, rate,
                                    _mem_mb(), pool_state)
                                if args.sleep_between > 0:
                                    await asyncio.sleep(args.sleep_between)
                        except asyncio.CancelledError:
                            raise
                        except Exception as e:
                            fail_streak += 1
                            elapsed = time.monotonic() - t0
                            logger.error(
                                "embed-backfill: iter FAILED after %.1fs (streak=%d) %s: %s\n%s",
                                elapsed, fail_streak, type(e).__name__, e,
                                traceback.format_exc())
                        if fail_streak >= args.max_consecutive_failures:
                            logger.error(
                                "embed-backfill: %d consecutive failures, giving up. "
                                "total=%d iters=%d wall=%.1fs",
                                fail_streak, total, iters, time.monotonic() - start)
                            break
                        if fail_streak > 0:
                            logger.info("embed-backfill: backing off %.1fs before retry", args.fail_backoff)
                            await asyncio.sleep(args.fail_backoff)
                    logger.info(
                        "embed-backfill: exit. total_processed=%d iters=%d wall=%.1fs stop_flag=%s",
                        total, iters, time.monotonic() - start, stop_flag["stop"])
                finally:
                    await close_pools()

            asyncio.run(_run())
