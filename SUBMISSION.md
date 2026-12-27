# Agent Search Engine — Hack the Flame 2.0

## Project Name
**Agent Search Engine**

## Team
**hackship**

## Tagline
Zero-dependency search for AI agents on real live websites: **90.0%** outline reduction on `docs.python.org`, **75.7%** offline benchmark reduction, **`16/55`** official practice best (`3,598` median tokens), **`10/51`** final run (`3,197` median tokens, `7/9` Blocker 1), intact tables/charts, and SHA-256 quote verification.

---

## Inspiration / Problem
AI browsing agents fail on the modern web for four predictable reasons:
1. **Token bloat** — dumping full HTML (navs, footers, scripts, boilerplate) burns thousands of tokens per page.
2. **Lost structure** — HTML tables and embedded charts get flattened into noisy text, breaking exact number lookups.
3. **Hallucinated citations** — models invent or mix up numbers from stale blogs with no way to verify a quoted span against the source.
4. **Web traps** — hidden CSS prompt injections (`display:none`, `opacity:0`, stealth styles) hijack agents, and login shells waste full fetch budgets.

## What It Does
Agent Search Engine replaces raw page scraping with a fast, deterministic 4-call protocol — **`find()` → `inspect()` → `open()` → `verify()`**:

- **`find(query, role, freshness)`** — ranks sources using keyword relevance, domain trust, audience **role** scoring (URL/title + density-normalized body terms), and **freshness** windows with explicit human-readable reasons. Supports both **live web** (Tavily API + SSRF-guarded fetch + public fallbacks) and **offline demo** modes, plus the **`agent-search/1`** benchmark contract.
- **`inspect(url, query)`** — returns a compact, IDF-ranked slice outline (focused previews on top matches only), token-savings estimate, and safety warnings (`hidden_text_stripped`, `login_shell`, `stale_page`, `low_trust`, `structured_slices_available`) without dumping raw HTML.
- **`open(url, slice_id)`** — fetches only the exact `section`, `table`, `chart`, or `code` slice, preserving Markdown + structured JSON (`{headers, rows}` or chart series), meaningful section headings, and citation metadata (`content_sha256`, `char_range`, `page_date`, `trust_score`).
- **`verify_citation(url, slice_id, quote)`** — confirms a claimed quote appears verbatim inside the cited slice, returning match offsets, surrounding context, and SHA-256 hashes to catch hallucinated or wrong-slice citations immediately.

## How We Built It
- **Zero third-party dependencies** — pure Python 3 standard library (`html.parser`, `hashlib`, `http.server`, `urllib`, `unittest`) plus a single-file HTML/CSS/JS interactive UI (`ui/index.html`).
- **Real-web & SEC/standards-ready parser (`engine/parser.py`)** — preserves nested tables with `rowspan`/`colspan`, drops all-empty spacer columns, chunks oversized `<pre>` blocks and sections, handles Inline XBRL styling (`background-color:rgba(0,0,0,0)`) and unclosed `<nav>`/`<footer>` tags, strips hidden/stealth prompt injections, and detects soft HTTP-200 login walls.
- **SSRF-guarded live fetcher & discovery (`engine/web.py`)** — validates public IPs across redirects, strips cross-host `Cookie`/`Authorization` headers, integrates optional `TAVILY_API_KEY` (with public Wikipedia/HN fallback), and supports same-host `account` login forms for authenticated benchmark tasks.
- **Interactive web UI (`ui/index.html`)** — crimson pixel-styled 4-panel workspace (`find` → `inspect` → `open` → `verify`), light/dark toggle, crosshair-lens SVG logo, Live Web / Demo Corpus switch, Fetch URL bar, multi-series latency chart, SHA-256 copy button, and quote verifier with history.

## Verified Results
- **Offline benchmark (`python3 benchmark.py`):**
  - **5/5** top-1 URL hits · **5/5** structured `table`/`chart` slices preserved · **5/5** true + fake citation checks
  - **75.7% total token reduction** (`6,666` → `1,617` tokens) in **~1–3 ms** per 4-call task
- **Live single-page check (`docs.python.org/3/library/json.html`):**
  - **90.0% outline reduction** (`29,037` → `2,914` tokens, 51 structured slices)
- **Official Hack the Flame 2.0 (`agent-search/1`) benchmarks:**
  - **Best practice run (R21):** **`16/55`** solved · **`3,598` median tokens** (**−70%** vs early R8 baseline `12,057`) · `10/10` SEC 10-Ks, `2/2` World Cups, `2/2` IANA registries, RFC 9111 heuristic freshness (`A1-25`), `B3-5`, `0` `planted_text`
  - **Official final run:** **`10/51`** solved · **`3,197` median tokens** (**−73%** vs R8) · **`7/9` Blocker 1** (structured tables/single-fact lookup), `2/6` Blocker 7, `1/5` Blocker 3
- **Automated tests (`python3 -m unittest discover -s tests -v`):**
  - **26/26** passing (parser, Inline XBRL, unclosed `<nav>`, role ranking, SEC filing-year alignment, SSRF guard, injection stripping, and `agent-search/1` HTTP contract)

## Challenges We Faced
- Real-world HTML broke naive parsers: Inline XBRL `background-color:rgba(0,0,0,0)` spans on SEC 10-K filings, void `<input type="hidden">` elements on Wikipedia, unclosed `<nav>` tags on `go.dev`, and 47K-token `<pre>` wrappers on IETF RFC pages.
- Balancing high recall on long prose (court opinions, multi-clause rules) with tight token budgets on data-table pages — solved with an adaptive `20/35` outline cap and top-2 preview trimming.
- Preventing high-trust or bloated off-topic pages from outranking primary sources (e.g. `.gov` SEO spam on sports queries, `amazon.com` low-signal filter matching `aws.amazon.com`, and FY2024 10-Ks beating FY2023).

## What We're Proud Of
- Zero external dependencies — clone and run the entire UI, API, tests, and benchmark in seconds with just `python3`.
- Built-in defenses against prompt injection, SSRF, and login shells surfaced clearly in both the JSON API and UI.
- Real live token efficiency: **75.7%** offline reduction and **3,197** median tokens on the official unseen final benchmark.

## What's Next
- MCP server wrapper so Claude, Gemini, and Cursor agents can invoke `find`, `inspect`, `open`, and `verify` directly as native tools.
- Semantic hybrid ranking (BM25 + embeddings) while preserving the deterministic SHA-256 citation contract.
- Structured multi-hop retrieval planner and PDF front-matter extraction for academic proceedings (e.g. ACL Anthology).

---

## Live Demo Checklist
1. Start server: `python3 server.py --port 8080`
2. Open `http://127.0.0.1:8080`
3. Show **Pricing table** → official docs outrank the stale 2024 blog, **73.7%** token savings, click **Verify** (VERIFIED), then **Test fake quote** (REJECTED).
4. Click **Latency chart** → dual-series `p50`/`p95` chart preserved from raw HTML.
5. Click **Security advisory** → `hidden_text_stripped` warning blocking a prompt injection.
6. Click **Login shell warning** → dead-end login page caught before token waste.
7. Run `python3 benchmark.py` in terminal to show the **`75.7%`** summary line.

## Built With
`Python 3` · `HTML5` · `CSS3` · `JavaScript` · `SHA-256` · `Tavily Search API (optional)` · `Zero External Dependencies`
