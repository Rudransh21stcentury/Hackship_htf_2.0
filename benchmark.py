"""Quick local benchmark for token savings, structure preservation, and citation verification."""

from __future__ import annotations

from datetime import date
import time

from engine.core import SearchEngine

TASKS = [
    {
        "name": "Pricing table lookup",
        "query": "VectorPulse Pro monthly price requests",
        "role": "sales",
        "freshness": "30d",
        "expect_url": "https://docs.vectorpulse.dev/pricing",
        "expect_kind": "table",
        "true_quote": "Pro | $49 | 600 | 25 GB | 99.9%",
        "fake_quote": "Pro | $29 | unlimited | 25 GB | 99.9%",
    },
    {
        "name": "Latency benchmark chart lookup",
        "query": "median retrieval latency chart p50",
        "role": "research",
        "freshness": "30d",
        "expect_url": "https://benchmarks.agentgrid.io/2026/search-latency",
        "expect_kind": "chart",
        "true_quote": "Inspect + Open Slice | 48 ms | 115 ms",
        "fake_quote": "Inspect + Open Slice | 5 ms | 10 ms",
    },
    {
        "name": "Citation accuracy table lookup",
        "query": "exact citation accuracy verified tokens",
        "role": "research",
        "freshness": "30d",
        "expect_url": "https://benchmarks.agentgrid.io/2026/search-latency",
        "expect_kind": "table",
        "true_quote": "Inspect + Open Slice | 480 | 97% | 98%",
        "fake_quote": "Readable Text Only | 480 | 99% | 99%",
    },
    {
        "name": "Migration breaking changes table",
        "query": "AsyncClient timeout_ms replacement v2",
        "role": "engineering",
        "freshness": "90d",
        "expect_url": "https://docs.python-guide.example/asyncio/migration-v2",
        "expect_kind": "table",
        "true_quote": "timeout_ms=5000 | timeout=5.0 | v2.0",
        "fake_quote": "timeout_ms=5000 | timeout_sec=5 | v3.0",
    },
    {
        "name": "Security advisory patched versions",
        "query": "scraper-core patched release version",
        "role": "security",
        "freshness": "30d",
        "expect_url": "https://security.vectorpulse.dev/advisories/vp-2026-041",
        "expect_kind": "table",
        "true_quote": "scraper-core | 1.0.0 - 1.4.2 | 1.4.3",
        "fake_quote": "scraper-core | 1.0.0 - 1.4.2 | 1.0.1",
    },
]


def main() -> None:
    engine = SearchEngine(today=date(2026, 12, 26))
    total_raw = 0
    total_used = 0
    hits = 0
    structure_ok = 0
    citation_ok = 0

    print(f"{'Task':<36} {'Raw Tok':>8} {'Used Tok':>9} {'Saved':>7} {'Kind':>7} {'Cite':>6} {'Time':>7}")
    print("-" * 86)

    for task in TASKS:
        t0 = time.perf_counter()
        found = engine.find(task["query"], role=task["role"], freshness=task["freshness"])
        top = found["results"][0]
        inspected = engine.inspect(top["url"], task["query"])
        best_slice = inspected["outline"][0]
        opened = engine.open(top["url"], best_slice["slice_id"])
        good_cite = engine.verify_citation(top["url"], best_slice["slice_id"], task["true_quote"])
        bad_cite = engine.verify_citation(top["url"], best_slice["slice_id"], task["fake_quote"])
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        used_tokens = inspected["outline_tokens_est"] + opened["tokens_est"]
        raw_tokens = opened["raw_page_tokens_est"]
        saved_pct = (1.0 - used_tokens / raw_tokens) * 100.0

        total_raw += raw_tokens
        total_used += used_tokens
        hit = top["url"] == task["expect_url"]
        kind_ok = opened["kind"] == task["expect_kind"]
        cite_pass = good_cite["verified"] is True and bad_cite["verified"] is False

        hits += int(hit)
        structure_ok += int(kind_ok)
        citation_ok += int(cite_pass)

        print(
            f"{task['name']:<36} {raw_tokens:>8} {used_tokens:>9} {saved_pct:>6.1f}% "
            f"{opened['kind']:>7} {'PASS' if cite_pass else 'FAIL':>6} {elapsed_ms:>6.2f}ms"
        )

    overall_saved = (1.0 - total_used / total_raw) * 100.0
    print("-" * 86)
    print(
        f"Summary: {hits}/{len(TASKS)} top-1 URL hits | "
        f"{structure_ok}/{len(TASKS)} expected table/chart slices | "
        f"{citation_ok}/{len(TASKS)} citation checks (true+fake) | "
        f"{overall_saved:.1f}% total token reduction ({total_raw} -> {total_used})"
    )


if __name__ == "__main__":
    main()
