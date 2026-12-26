"""Minimal stdlib HTTP/JSON server exposing /find, /inspect, /open, and /verify."""

from __future__ import annotations

import argparse
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
from typing import Any

from engine.core import SearchEngine
from engine.web import FetchError, UnsafeURLError, fetch_url_with_login, get_tavily_api_key

_UI_PATH = Path(__file__).resolve().parent / "ui" / "index.html"
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_WARNING_CODE_MAP = {
    "login_shell": "login_required",
    "hidden_text_stripped": "injection",
    "stale_page": "outdated",
    "outline_truncated": "partial",
    "slice_truncated": "partial",
}


def _contract_date(value: Any) -> str | None:
    if not value:
        return None
    s = str(value).strip()[:10]
    return s if _ISO_DATE_RE.match(s) else None


def _contract_warnings(warnings: list[dict[str, Any]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for w in warnings or []:
        raw_code = str(w.get("code") or "")
        mapped = _WARNING_CODE_MAP.get(raw_code)
        if not mapped:
            continue  # Avoid false_warning on normal pages
        detail = str(w.get("detail") or w.get("message") or raw_code).strip()[:300]
        key = (mapped, detail)
        if key not in seen:
            seen.add(key)
            out.append({"code": mapped, "detail": detail})
    return out


def _contract_kind(kind: Any) -> str:
    k = str(kind or "section").lower()
    return k if k in {"section", "table", "chart"} else "section"


def _to_contract_find(result: dict[str, Any]) -> dict[str, Any]:
    results = []
    for item in (result.get("results") or [])[:10]:
        url = str(item.get("url") or "")
        if not url.startswith(("http://", "https://")):
            continue
        trust_raw = item.get("trust_score", 50)
        trust = round(max(0.0, min(1.0, float(trust_raw) / 100.0)), 4)
        why = str(item.get("reason") or "Relevant match.").strip()[:300]
        results.append({
            "url": url,
            "title": str(item.get("title") or url),
            "date": _contract_date(item.get("date")),
            "trust": trust,
            "why": why,
        })
    return {"results": results}


def _to_contract_inspect(result: dict[str, Any]) -> dict[str, Any]:
    outline = []
    raw_outline = result.get("outline") or []
    # Adaptive cap: keep table-heavy pages tight (20 slices -> low tokens), give prose-heavy pages
    # (court opinions, multi-clause rules) 35 slices so exact holdings/amendments aren't trimmed.
    matched = [s for s in raw_outline if float(s.get("relevance") or 0.0) > 0.0]
    pool = matched if len(matched) >= 3 else raw_outline
    sec_count = sum(1 for s in pool if str(s.get("kind") or "") == "section")
    cap = 35 if (pool and sec_count / len(pool) >= 0.75) else 20
    chosen = pool[:cap]
    for idx, s in enumerate(chosen):
        sid = str(s.get("slice_id") or "").strip()[:200]
        if not sid:
            continue
        tokens = max(0, int(s.get("tokens_est") or 0))
        heading = str(s.get("heading") or sid).strip()
        preview = str(s.get("preview") or "").strip()
        # Compact query-centered preview ONLY on top 5 ranked slices to keep /inspect lean (~300-600t).
        if idx < 5 and preview and preview.lower() not in heading.lower():
            short_head = heading[:40].rstrip()
            short_prev = preview[:70].rstrip()
            title = f"{short_head} — {short_prev}"
        else:
            title = heading[:60]
        outline.append({
            "slice_id": sid,
            "kind": _contract_kind(s.get("kind")),
            "title": title,
            "tokens": tokens,
        })
    warnings = _contract_warnings(result.get("warnings") or [])
    # Enforce 64 KiB limit cleanly
    payload = {"outline": outline, "warnings": warnings}
    while len(outline) > 1 and len(json.dumps(payload).encode("utf-8")) > 60_000:
        outline = outline[:-1]
        payload = {"outline": outline, "warnings": warnings}
    return payload


def _to_contract_open(result: dict[str, Any]) -> dict[str, Any]:
    heading = str(result.get("heading") or "").strip()
    content = str(result.get("content") or "")
    # Preserve meaningful section/table headings (e.g. "2026-10-09 (3.54.0)" on SQLite changes.html).
    if heading and heading.lower() not in {"overview", "overview (table)", "content"} and heading.lower() not in content[:160].lower():
        content = f"## {heading}\n\n{content}"
    return {
        "slice_id": str(result.get("slice_id") or ""),
        "kind": _contract_kind(result.get("kind")),
        "content": content,
        "date": _contract_date((result.get("citation") or {}).get("page_date")),
        "warnings": _contract_warnings(result.get("warnings") or []),
    }


def _account_headers(body: dict[str, Any]) -> dict[str, str] | None:
    account = body.get("account")
    if not isinstance(account, dict):
        return None
    cookie = str(account.get("cookie") or "").strip()
    return {"Cookie": cookie} if cookie and "=" in cookie else None


def _ingest_with_optional_login(
    target_engine: SearchEngine,
    url: str,
    body: dict[str, Any],
    extra_headers: dict[str, str] | None,
) -> None:
    info = target_engine.ingest_url(url, extra_headers=extra_headers)
    account = body.get("account")
    if info.get("is_login_shell") and isinstance(account, dict):
        login_url = str(account.get("login_url") or "").strip()
        username = str(account.get("username") or "").strip()
        password = str(account.get("password") or "")
        if login_url and username and password:
            try:
                page = fetch_url_with_login(
                    url,
                    login_url=login_url,
                    username=username,
                    password=password,
                    extra_headers=extra_headers,
                )
                target_engine._add_fetched_page(page)
            except Exception:
                return


def make_handler(engine: SearchEngine) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _send_html(self, status: int, html: str) -> None:
            body = html.encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, indent=2).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                return

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object")
            return data

        def do_GET(self) -> None:
            if self.path in {"/", "/index.html"}:
                if _UI_PATH.exists():
                    self._send_html(200, _UI_PATH.read_text(encoding="utf-8"))
                else:
                    self._send_json(404, {"error": "UI file not found"})
            elif self.path == "/api":
                self._send_json(
                    200,
                    {
                        "service": "agent-search-engine",
                        "live_web": True,
                        "search_provider": "tavily" if get_tavily_api_key() else "public_fallback",
                        "endpoints": {
                            "GET /": "Visual browser UI (Live Web + Demo Corpus)",
                            "GET /api": "JSON endpoint schema",
                            "GET /health": "Health check",
                            "POST /find": {
                                "query": "str",
                                "role": "str",
                                "freshness": "str|int|null",
                                "mode": "'live' | 'demo' (default 'demo')",
                                "limit": "int (default 5)",
                            },
                            "POST /ingest": {"url": "str (public http/https URL)"},
                            "POST /inspect": {"url": "str", "query": "str"},
                            "POST /open": {"url": "str", "slice_id": "str"},
                            "POST /verify": {"url": "str", "slice_id": "str", "quote": "str"},
                        },
                        "corpus_urls": sorted(engine._docs.keys()),
                    },
                )
            elif self.path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
            elif self.path == "/health":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "service": "agent-search-engine",
                        "live_web": True,
                        "search_provider": "tavily" if get_tavily_api_key() else "public_fallback",
                    },
                )
            else:
                self._send_json(404, {"error": f"Unknown GET path: {self.path}"})

        def do_POST(self) -> None:
            is_contract_call = False
            try:
                body = self._read_json()
                is_contract_call = body.get("contract") == "agent-search/1"
                has_account = isinstance(body.get("account"), dict)
                extra_headers = _account_headers(body)
                # Isolate any account-scoped request in an ephemeral engine so cookies/account pages never leak across requests.
                target_engine = (
                    SearchEngine(corpus=(), today=engine.today)
                    if (is_contract_call and has_account)
                    else engine
                )

                if self.path == "/find":
                    default_mode = "live" if is_contract_call else "demo"
                    mode = str(body.get("mode", default_mode)).strip().lower()
                    source = body.get("source") if isinstance(body.get("source"), dict) else None
                    search_url = str(source.get("search_url")).strip() if source and source.get("search_url") else None
                    limit = min(10, max(1, int(body.get("limit", 10 if is_contract_call else 5))))
                    kwargs = {
                        "query": str(body.get("query", "")),
                        "role": body.get("role") or "general",
                        "freshness": body.get("freshness"),
                        "limit": limit,
                    }
                    if mode == "live" or search_url:
                        result = target_engine.find_live(**kwargs, search_url=search_url, extra_headers=extra_headers)
                    else:
                        result = target_engine.find(**kwargs)
                    self._send_json(200, _to_contract_find(result) if is_contract_call else result)
                elif self.path == "/ingest":
                    result = target_engine.ingest_url(str(body["url"]), extra_headers=extra_headers)
                    self._send_json(200, result)
                elif self.path == "/inspect":
                    url = str(body["url"])
                    if is_contract_call and (has_account or not target_engine.has_url(url)):
                        _ingest_with_optional_login(target_engine, url, body, extra_headers)
                    result = target_engine.inspect(
                        url=url,
                        query=str(body.get("query", "")),
                    )
                    self._send_json(200, _to_contract_inspect(result) if is_contract_call else result)
                elif self.path == "/open":
                    url = str(body["url"])
                    if is_contract_call and (has_account or not target_engine.has_url(url)):
                        _ingest_with_optional_login(target_engine, url, body, extra_headers)
                    result = target_engine.open(
                        url=url,
                        slice_id=str(body["slice_id"]),
                    )
                    self._send_json(200, _to_contract_open(result) if is_contract_call else result)
                elif self.path == "/verify":
                    result = engine.verify_citation(
                        url=str(body["url"]),
                        slice_id=str(body["slice_id"]),
                        quote=str(body["quote"]),
                    )
                    self._send_json(200, result)
                else:
                    msg = f"Unknown POST path: {self.path}"
                    self._send_json(404, {"error": {"code": "not_found", "message": msg}} if is_contract_call else {"error": msg})
            except UnsafeURLError as exc:
                self._send_json(400, {"error": {"code": "blocked", "message": str(exc)}} if is_contract_call else {"error": str(exc)})
            except FetchError as exc:
                code = "not_found" if "HTTP 404" in str(exc) else "blocked" if "HTTP 403" in str(exc) or "HTTP 401" in str(exc) else "internal"
                self._send_json(502, {"error": {"code": code, "message": str(exc)}} if is_contract_call else {"error": str(exc)})
            except KeyError as exc:
                self._send_json(404, {"error": {"code": "not_found", "message": str(exc)}} if is_contract_call else {"error": str(exc)})
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json(400, {"error": {"code": "unsupported", "message": str(exc)}} if is_contract_call else {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": {"code": "internal", "message": str(exc)}} if is_contract_call else {"error": str(exc)})

        def log_message(self, fmt: str, *args: Any) -> None:
            return  # Keep server output clean during tests/benchmarks

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the agent search engine HTTP server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--today", default="", help="Optional YYYY-MM-DD pin for deterministic freshness scoring")
    args = parser.parse_args()

    pinned_today = date.fromisoformat(args.today) if args.today else date.today()
    engine = SearchEngine(today=pinned_today)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(engine))
    print(f"Agent Search Engine listening on http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
