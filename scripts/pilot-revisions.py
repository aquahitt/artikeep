"""Synthetic #64 fixtures. No participant information or telemetry."""
import argparse
import statistics
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from artikeep import __version__, server
from artikeep.store import Store


def benchmark(store):
    for i in range(30):
        for n in range(3):
            store.save_item(str(i), {"plan.md": str(n).encode().ljust(4096, b"x")}, agent="codex",
                            title="Report %d" % i, main="plan.md")
    app = server.App(store, 8765)
    samples = []
    with patch.object(store, "version_files", wraps=store.version_files) as scan:
        for _ in range(21):
            start = time.perf_counter()
            app.page()
            samples.append(1000 * (time.perf_counter() - start))
        print("%s first %.1f ms, warm median %.1f ms, %d source scans" %
              (__version__, samples[0], statistics.median(samples[1:]), scan.call_count))
        assert not scan.called
    entries = store.load()["items"].values()
    if all("sources" in e["versions"][0] for e in entries):
        from artikeep.verify import verify
        results = [verify(store, e, v["n"]) for e in entries for v in e["versions"]]
        print(sum(r["status"] != "verified" for r in results), "unexpected results of", len(results))
        assert all(r["status"] == "verified" for r in results)


def setup(store):
    for value in (b"draft", b"approved"):
        report, _ = store.save_item("report", {"plan.md": value}, agent="codex", title="Report",
                                    main="plan.md", request="TEST_REQUEST", origin="/TEST_SOURCE/plan.md")
    store.mark(report["dir"], 2, "chosen")
    (store.item_dir(report) / "plan.md").write_bytes(b"unsaved edit")
    page, _ = store.save_item("page", {"index.html": b'<p>Welcome</p><img src="img/logo.svg">',
                                        "img/logo.svg": b'<svg xmlns="http://www.w3.org/2000/svg"/>'},
                              main="index.html", title="Landing", agent="codex")
    (store.item_dir(page) / page["versions"][0]["dir"] / "img/logo.svg").unlink()
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", action="store_true", help="start a fresh participant session")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as root:
        store = Store(Path(root)).ensure()
        store.kick = lambda: None
        if args.serve:
            report = setup(store)
            before = store.manifest_path.read_bytes()
            status = server.serve(store, args.port)
            print("Working edits retained:", (store.item_dir(report) / "plan.md").read_bytes() == b"unsaved edit")
            print("Catalog unchanged:", before == store.manifest_path.read_bytes())
            sys.exit(status)
        benchmark(store)
