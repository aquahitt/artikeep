"""Run with python3 scripts/bench-history.py. No archive or system caches are cleared."""
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from artikeep.search import search
from artikeep.store import Store


def benchmark(count):
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(tmp)
        store.save({"version": 1, "items": {}})
        items = {}
        for i in range(count // 10):
            key = str(i)
            versions = []
            items[key] = {"dir": key, "title": "Plan " + key, "versions": versions, "main": "plan.md"}
            for n in range(1, 11):
                folder = "versions/%03d" % n
                d = store.items / key / folder
                d.mkdir(parents=True)
                text = ("pickup" if n == 1 else "delivery") + str(n)
                (d / "plan.md").write_bytes(text.encode().ljust(4096, b"x"))
                versions.append({"dir": folder, "n": n, "at": "2026-11-%02d" % n})
        store.save({"items": items})
        samples = []
        for _ in range(6):
            start = time.perf_counter()
            hits = search(store, "pickup", history=True, limit=count)
            samples.append((time.perf_counter() - start) * 1000)
            assert len(hits) == len(items)
        assert not store.cache.exists()
        print("%d versions, first %.1f ms, warm median %.1f ms, index 0 bytes" %
              (count, samples[0], statistics.median(samples[1:])))


if __name__ == "__main__":
    for size in (330, 3300):
        benchmark(size)
