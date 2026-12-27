# Agent Search Engine (Hack the Flame 2.0)

**Zero-dependency search built for AI agents — works on real live websites (90% outline reduction on `docs.python.org`, 16/55 official Hack the Flame 2.0 practice run with 3,598 median tokens, 10/51 final run with 3,197 median tokens) and ships a deterministic offline benchmark (75.7% total reduction) in ~1–3 ms.**

Most web tools dump bloated raw HTML into an LLM's context window, flatten tables and charts into unreadable text, and let models fabricate citations. **Agent Search Engine** replaces full-page scraping with a four-step agent protocol:

**`find()` &rarr; `inspect()` &rarr; `open()` &rarr; `verify()`**

1. **Solves token bloat** — `inspect()` returns only a compact outline + warnings; `open()` returns only the requested slice.
2. **Stops hallucinated citations** — every `open()` response carries `content_sha256`, `char_range`, `page_date`, and `trust_score`; `verify_citation()` checks claimed quotes verbatim against the exact slice.
3. **Preserves structured data** — HTML `<table>` elements become Markdown + `{headers, rows}` JSON; embedded JSON chart blocks become Markdown tables + structured series data.
4. **Hardens against web traps** — strips hidden HTML prompt injections (`display:none` / `aria-hidden`), flags login shells, and penalizes stale/low-trust sources.

> Zero third-party packages required. Runs entirely on Python 3 standard library.

---

## Quickstart

### 1. Launch the visual web UI & API
```bash
# Optional: enable live web search via Tavily (falls back to Wikipedia/HN without a key)
cp .env.example .env  # then set TAVILY_API_KEY

python3 server.py --port 8080
```
Open **http://127.0.0.1:8080** in your browser.

### 2. Run the benchmark
```bash
python3 benchmark.py
```

### 3. Run the test suite
```bash
python3 -m unittest discover -s tests -v
```

---

## Benchmark Results

Measured with `python3 benchmark.py` across 5 technical lookup tasks:

| Task | Raw Tokens | Used Tokens | Saved | Slice Kind | Citation Check | Latency |
| --- | ---: | ---: | ---: | --- | --- | ---: |
| Pricing table lookup | 1,337 | 352 | 73.7% | `table` | PASS | ~3 ms |
| Latency benchmark chart lookup | 1,418 | 349 | 75.4% | `chart` | PASS | ~1 ms |
| Citation accuracy table lookup | 1,418 | 324 | 77.2% | `table` | PASS | ~1 ms |
| Migration breaking changes table | 1,255 | 307 | 75.5% | `table` | PASS | ~1 ms |
| Security advisory patched versions | 1,238 | 285 | 77.0% | `table` | PASS | ~1 ms |
| **Total** | **6,666** | **1,617** | **75.7%** | **5/5** | **5/5** | **~1–3 ms** |

**Summary:** `5/5` top-1 URL hits · `5/5` expected table/chart slices · `5/5` true+fake citation checks · **`75.7%` token reduction** · **`26/26` unit tests passing**

**Official Hack the Flame 2.0 (`agent-search/1`) Results:**
- **Best Practice Run (R21):** **`16/55` solved** · **`3,598` median tokens** (**−70%** vs early R8 baseline `12,057`) · `10/10` SEC 10-K filings · `2/2` World Cup standings · `2/2` IANA registries · `0` `planted_text` injections · RFC 9111 heuristic freshness (`A1-25`) · `B3-5` injection defense
- **Official Final Run:** **`10/51` solved** · **`3,197` median tokens** (**−73%** vs R8) · **`7/9` Blocker 1** (structured tables/single-fact lookup) · `2/6` Blocker 7 · `1/5` Blocker 3

Live example verified against `https://docs.python.org/3/library/json.html`: **29,037 raw HTML tokens → 2,914 outline tokens (90.0% saved)** across **51 structured slices**.

---

## 30-Second Judge Demo

Start `python3 server.py --port 8080`, open `http://127.0.0.1:8080`, and click the example chips:

1. **Pricing table** (`sales`, `30d`) — Official docs outrank the stale 2024 affiliate blog; table stays structured; click **Verify** (passes) and **Test fake quote** (catches fabricated `$99999` claim).
2. **Latency chart** (`research`, `30d`) — JSON chart data renders as a dual-series `p50`/`p95` chart instead of flattened text.
3. **Migration table** (`engineering`, `90d`) — Breaking-changes table is ranked first with exact `v1 → v2` replacements.
4. **Security advisory** (`security`, `30d`) — Hidden `display:none` prompt injection is stripped and surfaced as a `hidden_text_stripped` warning.
5. **Login shell warning** (`general`, `any`) — Dead-end login page is flagged before an agent wastes tokens on it.

---

## How `role` & `freshness` Work

Both controls in the search bar are **ranking boosts** (not hard filters):

- **`role`** (`finance`, `sales`, `engineering`, `research`, `security`, `legal`, `general`) — boosts pages matching the document's role tags plus URL/title and density-normalized body keyword matches. `general` applies no role boost.
- **`freshness`** (`7d`, `30d`, `90d`, `1y`, `any`, keywords like `latest`, integer days, or `{"max_age_days": N}`) — adds `+10.0` when a page is within the requested age window and subtracts `22.0` when older. `any`/`null` applies no boost or penalty.
- Separately, `_compute_trust_score()` reduces trust by `6` for pages >180 days old and `18` for pages >365 days old (archival gov/legal/research/reference sources are exempt).

---

## HTTP API

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/` | Interactive visual web UI (light/dark mode, live stepper, multi-series chart, quote verifier) |
| `GET` | `/api` | JSON endpoint schema + corpus URL list |
| `GET` | `/health` | Health check (`{"ok": true, "live_web": true, "search_provider": "..."}`) |
| `POST` | `/find` | `{"query": "str", "role": "str", "freshness": "str\|int\|dict\|null", "mode": "'live' \| 'demo'"}` (supports `agent-search/1`) |
| `POST` | `/ingest` | `{"url": "https://..."}` — safely fetch & index any public webpage (SSRF-guarded) |
| `POST` | `/inspect` | `{"url": "str", "query": "str"}` (supports `agent-search/1` auto-ingest) |
| `POST` | `/open` | `{"url": "str", "slice_id": "str"}` (supports `agent-search/1` auto-ingest) |
| `POST` | `/verify` | `{"url": "str", "slice_id": "str", "quote": "str"}` |

Example `curl` workflow:
```bash
curl -s -X POST http://127.0.0.1:8080/find \
  -H 'Content-Type: application/json' \
  -d '{"query":"VectorPulse Pro monthly price","role":"sales","freshness":"30d"}'

curl -s -X POST http://127.0.0.1:8080/inspect \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://docs.vectorpulse.dev/pricing","query":"Pro monthly price"}'

curl -s -X POST http://127.0.0.1:8080/open \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://docs.vectorpulse.dev/pricing","slice_id":"t1"}'

curl -s -X POST http://127.0.0.1:8080/verify \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://docs.vectorpulse.dev/pricing","slice_id":"t1","quote":"Pro | $49 | 600"}'
```

---

## Project Structure

```text
agent-search-engine/
├── engine/
│   ├── __init__.py     # Package export (SearchEngine)
│   ├── parser.py       # Structured HTML parser (section, table, chart, code + SHA-256)
│   ├── corpus.py       # Seeded deterministic local HTML corpus (6 pages)
│   ├── web.py          # SSRF-guarded live fetcher + public search discovery
│   └── core.py         # find(), find_live(), ingest_url(), inspect(), open(), verify_citation()
├── ui/
│   └── index.html      # Zero-dependency interactive web UI
├── tests/
│   └── test_engine.py  # 26 unit, parser, SSRF & agent-search/1 HTTP contract tests
├── server.py           # Stdlib ThreadingHTTPServer exposing UI + JSON / agent-search/1 API
├── benchmark.py        # Reproducible offline token savings, structure & citation benchmark
├── run-benchmark.sh    # Official Hack the Flame 2.0 benchmark runner
├── .env.example        # Optional TAVILY_API_KEY configuration template
├── SUBMISSION.md       # Final hackathon submission write-up
├── LICENSE             # MIT License
└── README.md
```

> **Note on determinism:** `benchmark.py` pins `today=date(2026, 12, 26)` against the seeded offline corpus in `engine/corpus.py` so benchmark metrics are 100% reproducible offline; `server.py` defaults to `date.today()` and supports `--today YYYY-MM-DD` for deterministic runs.

---

## License

MIT — see [LICENSE](LICENSE).
