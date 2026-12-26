"""Optional reproducible stress test with only synthetic records.

python tests/benchmark.py --count 100000 --memory-mib 256
The address-space limit is supported on Linux only.
"""

import argparse
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from yeartrace import bridge, db, jobs, review, triage


def benchmark(n, root):
    home = root / "data"
    p = root / "batch.jsonl"
    with p.open("w", encoding="utf-8") as f:
        for i in range(n):
            f.write(
                db.dump(
                    {
                        "id": f"synthetic-{i}",
                        "chat": f"年度项目组{i % 23}",
                        "chat_type": "group",
                        "sender": f"成员{i % 7}",
                        "time": f"2025-{i % 12 + 1:02d}-{i % 28 + 1:02d} 09:18:33",
                        "text": f"整理项目评审会的纪要并记录后续行动项，时间确认后再发正式通知。批次 {i}。"
                        + ("年度验收通过" if i % 800 == 0 else ""),
                    }
                )
                + "\n"
            )
    t = time.perf_counter()

    def ingest():
        ix = jobs.enqueue(
            home,
            {
                "module": "chat",
                "authorized": True,
                "start": "2025-01-01",
                "end": "2025-12-31",
                "path": str(p),
            },
        )
        jobs.run_one(home, ix=ix)
        with db.connect(home) as c:
            return jobs.report(c, jobs._job(c, ix))

    first = ingest()
    assert first["stats"]["done"] == n and not first["stats"]["failed"], first
    print("ingest", n, round(time.perf_counter() - t, 3), flush=True)
    t = time.perf_counter()
    second = ingest()
    assert second["stats"]["skipped"] == n, second
    print("duplicate_import", n, round(time.perf_counter() - t, 3), flush=True)
    with db.connect(home) as c:
        for label, fn, expected in [
            ("overview", lambda: review.overview(c, 2025)["counts"]["chat"], n),
            (
                "local_search",
                lambda: review.search(c, {"year": 2025, "query": "年度验收通过"})["total"],
                (n + 799) // 800,
            ),
            (
                "local_directory",
                lambda: triage.local_page(c, {"year": 2025})["groups"],
                min(n, 23),
            ),
            (
                "directory_snapshot",
                lambda: bridge.grant(
                    c, {"year": 2025, "ack": True, "scope": "catalog", "samples": False}
                )["count"],
                min(n, 23),
            ),
            (
                "selected_chat",
                lambda: bridge.grant(
                    c, {"year": 2025, "ack": True, "scope": "evidence", "channels": ["C1"]}
                )["count"],
                (n + 22) // 23,
            ),
            (
                "scope",
                lambda: bridge.grant(c, {"year": 2025, "ack": True, "scope": "evidence"})["count"],
                n,
            ),
        ]:
            t = time.perf_counter()
            count = fn()
            print(label, count, round(time.perf_counter() - t, 3))
            assert count == expected
    for q in ("", "年度验收通过"):
        t = time.perf_counter()
        page = bridge.search(home, year=2025, query=q)
        assert len(page["results"]) <= 10 and page["total"] == ((n + 799) // 800 if q else n)
        print("mcp", page["total"], round(time.perf_counter() - t, 3), flush=True)
    print("db_bytes", (home / "yeartrace.sqlite3").stat().st_size)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--count", type=int, default=10000)
    p.add_argument("--memory-mib", type=int, default=0)
    config = p.parse_args()
    if config.memory_mib:
        if not sys.platform.startswith("linux"):
            p.error("Linux only for --memory-mib")
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (config.memory_mib * 2**20,) * 2)
    with tempfile.TemporaryDirectory() as tmp:
        benchmark(config.count, Path(tmp).resolve())
    if config.memory_mib:
        print("rss_kib", resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
