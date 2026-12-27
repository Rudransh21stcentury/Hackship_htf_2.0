# Hack the Flame 2.0 — Submission Draft

Copy and paste the sections below into your hackathon submission form (e.g., Devpost / Luma / DoraHacks).

---

## Project Name
**Agent Search Engine**

## Tagline (one-liner)
Zero-dependency search for AI agents on real live websites: 90% outline reduction on `docs.python.org`, 75.7% offline benchmark reduction, `16/55` practice best (`3,598` medTok), `10/51` final run (`3,197` medTok, `7/9` Blocker 1), intact tables/charts, and SHA-256 quote verification.

---

## Inspiration / Problem
AI browsing agents fail on the modern web for four predictable reasons:
1. **Token bloat** — dumping full HTML (navs, footers, scripts, boilerplate) burns thousands of tokens per page.
2. **Lost structure** — HTML tables and embedded charts get flattened into noisy text, breaking exact number lookups.
3. **Hallucinated citations** — models invent or mix up numbers from stale blogs with no way to verify a quoted span against the source.
4. **Web traps** — hidden CSS prompt injections (`display:none` / `aria-hidden`) hijack agents, and login shells waste full fetch budgets.

## What It Does
Agent Search Engine replaces raw page scraping with a fast, deterministic 4-call protocol — **`find()` → `inspect()` → `open()` → `verify()`**:

- **`find(query, role, freshness)`** — ranks sources using keyword relevance, domain trust, audience **role** boost, and **freshness** window (with explicit human-readable reasons for every score).
- **`inspect(url, query)`** — returns only a compact slice outline, token-savings estimate, and safety warnings (`hidden_text_stripped`, `login_shell`, `stale_page`, `low_trust`, `structured_slices_available`) without dumping raw HTML.
- **`open(url, slice_id)`** — fetches only the exact `section`, `table`, `chart`, or `code` slice, preserving Markdown + structured JSON (`{headers, rows}` or chart series), plus citation metadata (`content_sha256`, `char_range`, `page_date`, `trust_score`).
- **`verify_citation(url, slice_id, quote)`** — confirms a claimed quote appears verbatim inside the cited slice, catching hallucinated or wrong-slice citations immediately.

## How We Built It
- **Zero third-party dependencies** — pure Python 3 standard library (`html.parser`, `hashlib`, `http.server`, `unittest`) plus a single-file HTML/CSS/JS interactive UI (`ui/index.html`).
- **Deterministic local corpus & benchmark** — `engine/corpus.py` seeds 6 realistic pages (official pricing docs, latency benchmark chart, async migration guide, security advisory with a hidden prompt injection, stale 2024 affiliate blog, and a login shell) so every demo and test is instant and reproducible offline.
- **Interactive web UI** — frosted light/dark theme, live `find → inspect → open → verify` stepper, instant re-ranking on `Role`/`Fresh` changes, dual-series animated latency bar chart, SHA-256 copy button, and a one-click **Test fake quote** button.

## Verified Results
From `python3 benchmark.py`:
- **5/5** top-1 URL hits
- **5/5** expected structured `table`/`chart` slices preserved
- **5/5** citation verification checks (accepting real quotes & rejecting fabricated ones)
- **75.7% total token reduction** (`6,666` → `1,617` tokens)
- **90.0% outline reduction on live `docs.python.org/3/library/json.html`** (`29,037` → `2,914` tokens, 51 slices)
- **16/55 official `agent-search/1` practice run best (R21)** at **`3,598` median tokens** (`10/10` SEC 10-Ks, `2/2` World Cups, `2/2` IANA registries, `A1-25` RFC 9111, `B3-5`, `0` `planted_text`); **10/51 final run** at **`3,197` median tokens** (`7/9` Blocker 1)
- **~1–3 ms** end-to-end latency per 4-call offline task
- **26/26** unit, SSRF-guard, parser & HTTP contract tests passing (`python3 -m unittest discover -s tests -v`)

## Challenges We Faced
- Designing a single slicing abstraction that preserves tables, embedded JSON charts, and code blocks while stripping hidden DOM nodes (`display:none`, `aria-hidden`) *before* any model sees the text.
- Making citation checks strict enough to catch subtly altered numbers (`$49` vs `$29`) without breaking on whitespace differences.

## What We're Proud Of
- Zero dependencies — judges can clone and run the entire UI, API, tests, and benchmark in under 5 seconds with just `python3`.
- Built-in defenses against prompt injection and login shells surfaced clearly in both the JSON API and UI.

## What's Next
- Optional live URL ingestion (`POST /ingest`) with SSRF protection and caching.
- MCP server wrapper so Claude/Gemini/Cursor agents can call `find`, `inspect`, `open`, and `verify` directly as native tools.
- Semantic hybrid ranking (BM25 + embeddings) while keeping the same deterministic citation contract.

---

## Live Demo Checklist (30–60 sec)
1. Start server: `python3 server.py --port 8080`
2. Open `http://127.0.0.1:8080`
3. Show **Pricing table** → point out official docs beating stale 2024 blog, **61.9%+** token savings, click **Verify** (VERIFIED), then **Test fake quote** (REJECTED).
4. Click **Latency chart** → show dual-series `p50`/`p95` chart preserved from raw HTML.
5. Click **Security advisory** → show `hidden_text_stripped` warning blocking a prompt injection.
6. Click **Login shell warning** → show dead-end login page caught before token waste.
7. Run `python3 benchmark.py` in terminal to show the `65.8%` summary line.

## Built With
`Python` · `HTML5` · `CSS3` · `JavaScript` · `SHA-256` · `Zero External Dependencies`
