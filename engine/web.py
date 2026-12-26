"""Safe live web fetching and real-website discovery using only Python stdlib."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
import html as html_lib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
from typing import Any
from urllib.error import HTTPError, URLError
from http.cookiejar import CookieJar
from urllib.parse import parse_qs, quote_plus, unquote, urlencode, urljoin, urlparse
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, Request, build_opener

USER_AGENT = "AgentSearchEngine/1.0 (+HackTheFlame2)"
DEFAULT_TIMEOUT = 9.0
MAX_BYTES = 15_000_000  # 15 MB safety cap (large enough for SEC 10-K filings)
_ALLOWED_SCHEMES = {"http", "https"}
_ALLOWED_CONTENT_TYPES = {"text/html", "application/xhtml+xml", "text/plain"}
_SKIP_EXTENSIONS = (
    ".pdf", ".zip", ".gz", ".tar", ".png", ".jpg", ".jpeg", ".gif", ".webp",
    ".svg", ".ico", ".mp3", ".mp4", ".mov", ".avi", ".exe", ".dmg", ".bin",
)
_LOW_SIGNAL_DOMAINS = (
    "instagram.com", "facebook.com", "twitter.com", "x.com", "tiktok.com",
    "pinterest.com", "linkedin.com", "youtube.com", "youtu.be", "quora.com",
    "grokipedia.com", "ebay.com", "etsy.com", "aliexpress.com", "temu.com",
    "poshmark.com", "mercari.com", "amazon.com", "walmart.com",
)
_PRIMARY_DOMAINS = (
    ".gov", ".mil", ".gc.ca", ".edu", "wikipedia.org", "sec.gov", "courtlistener.com",
    "justia.com", "law.cornell.edu", "caselaw.findlaw.com", "oyez.org",
    "aclanthology.org", "docs.djangoproject.com", "djangoproject.com",
    "go.dev", "sqlite.org", "ruby-lang.org", "developers.cloudflare.com",
    "rfc-editor.org", "datatracker.ietf.org", "httpwg.org", "iana.org",
    "postgresql.org", "docs.python.org", "peps.python.org", "w3.org",
    "docs.aws.amazon.com", "aws.amazon.com", "cloud.google.com", "docs.cloud.google.com",
)
_DDG_CHALLENGE_MARKERS = (
    "anomaly-modal",
    "unusual traffic",
    "captcha",
    "verify you are human",
    "bot check",
    "please complete the following challenge",
)


class UnsafeURLError(ValueError):
    """Raised when a URL uses a disallowed scheme or resolves to a private address."""


class FetchError(RuntimeError):
    """Raised when fetching a remote URL fails."""


@dataclass(frozen=True)
class FetchedPage:
    url: str
    final_url: str
    html: str
    date: str | None
    content_type: str
    status: int


def _is_public_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_public_url(url: str) -> str:
    """Validate that url is http(s) and does not target localhost/private IPs."""
    raw = url.strip()
    if not raw:
        raise UnsafeURLError("URL is empty")
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in _ALLOWED_SCHEMES:
        raise UnsafeURLError(f"Only http/https URLs are allowed (got '{parsed.scheme or 'none'}')")
    host = parsed.hostname
    if not host:
        raise UnsafeURLError("URL is missing a hostname")
    if host.lower() in {"localhost", "localhost.localdomain"} or host.lower().endswith(".local"):
        raise UnsafeURLError(f"Blocked local hostname: {host}")

    # Direct IP literal check
    try:
        ipaddress.ip_address(host)
        if not _is_public_ip(host):
            raise UnsafeURLError(f"Blocked non-public IP address: {host}")
        return raw
    except ValueError:
        pass

    # DNS resolution check (best-effort SSRF guard)
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise FetchError(f"Could not resolve hostname '{host}': {exc}") from exc

    ips = {info[4][0] for info in infos if info and info[4]}
    if not ips:
        raise FetchError(f"Hostname '{host}' did not resolve to any IP address")
    for ip_str in ips:
        if not _is_public_ip(ip_str):
            raise UnsafeURLError(f"Blocked hostname '{host}' resolving to non-public IP {ip_str}")
    return raw


class _SafeRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req: Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Request | None:
        validate_public_url(newurl)
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None:
            orig_host = (urlparse(req.full_url).hostname or "").lower()
            dest_host = (urlparse(newurl).hostname or "").lower()
            if orig_host != dest_host:
                new_req.remove_header("Cookie")
                new_req.remove_header("Authorization")
        return new_req


def _extract_last_modified(header_val: str | None) -> str | None:
    if not header_val:
        return None
    try:
        return parsedate_to_datetime(header_val).date().isoformat()
    except (TypeError, ValueError):
        return None


def _decode_body(raw: bytes, content_type_header: str) -> str:
    m = re.search(r"charset=([^\s;]+)", content_type_header, re.IGNORECASE)
    encodings = [m.group(1).strip("\"'")] if m else []
    encodings.extend(["utf-8", "latin-1"])
    for enc in encodings:
        try:
            return raw.decode(enc, errors="replace")
        except LookupError:
            continue
    return raw.decode("utf-8", errors="replace")


def fetch_url(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    max_bytes: int = MAX_BYTES,
    extra_headers: dict[str, str] | None = None,
) -> FetchedPage:
    """Safely fetch a real public HTTP/HTTPS webpage."""
    safe_url = validate_public_url(url)
    opener = build_opener(_SafeRedirectHandler())
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.1",
        "Accept-Language": "en-US,en;q=0.8",
    }
    if extra_headers:
        headers.update(extra_headers)
    req = Request(safe_url, headers=headers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            final_url = resp.geturl()
            content_type_header = resp.headers.get("Content-Type", "text/html")
            media_type = content_type_header.split(";")[0].strip().lower()
            if media_type and media_type not in _ALLOWED_CONTENT_TYPES:
                raise FetchError(f"Unsupported content type '{media_type}' for {final_url}")
            raw = resp.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raw = raw[:max_bytes]
            text = _decode_body(raw, content_type_header)
            if media_type == "text/plain":
                text = f"<html><head><title>{html_lib.escape(final_url)}</title></head><body><pre>{html_lib.escape(text)}</pre></body></html>"
            return FetchedPage(
                url=safe_url,
                final_url=final_url,
                html=text,
                date=_extract_last_modified(resp.headers.get("Last-Modified")),
                content_type=media_type or "text/html",
                status=int(getattr(resp, "status", 200)),
            )
    except UnsafeURLError:
        raise
    except HTTPError as exc:
        raise FetchError(f"HTTP {exc.code} fetching {safe_url}: {exc.reason}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise FetchError(f"Failed to fetch {safe_url}: {exc}") from exc


def fetch_url_with_login(
    target_url: str,
    *,
    login_url: str,
    username: str,
    password: str,
    timeout: float = DEFAULT_TIMEOUT,
    max_bytes: int = MAX_BYTES,
    extra_headers: dict[str, str] | None = None,
) -> FetchedPage:
    """Authenticate via same-host login form inside an ephemeral CookieJar, then fetch target_url."""
    safe_target = validate_public_url(target_url)
    safe_login = validate_public_url(login_url)
    if (urlparse(safe_target).hostname or "").lower() != (urlparse(safe_login).hostname or "").lower():
        raise UnsafeURLError("login_url must match target_url hostname")

    jar = CookieJar()
    opener = build_opener(_SafeRedirectHandler(), HTTPCookieProcessor(jar))
    base_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.1",
        "Accept-Language": "en-US,en;q=0.8",
    }
    if extra_headers:
        base_headers.update(extra_headers)

    # 1. GET login form to pick up CSRF hidden inputs and actual field names.
    action_url = safe_login
    fields: dict[str, str] = {"username": username, "password": password}
    try:
        with opener.open(Request(safe_login, headers=base_headers), timeout=timeout) as resp:
            form_html = _decode_body(resp.read(min(max_bytes, 250_000)), resp.headers.get("Content-Type", "text/html"))
        form_m = re.search(r"<form\b([^>]*)>(.*?)</form>", form_html, re.IGNORECASE | re.DOTALL)
        if form_m:
            act_m = re.search(r'action=["\']([^"\']*)["\']', form_m.group(1), re.IGNORECASE)
            if act_m and act_m.group(1).strip():
                candidate_act = validate_public_url(urljoin(safe_login, html_lib.unescape(act_m.group(1).strip())))
                if (urlparse(candidate_act).hostname or "").lower() == (urlparse(safe_login).hostname or "").lower():
                    action_url = candidate_act
            parsed_fields: dict[str, str] = {}
            user_field = None
            pass_field = None
            for inp in re.finditer(r"<input\b([^>]*)>", form_m.group(2), re.IGNORECASE):
                attrs = inp.group(1)
                nm = re.search(r'name=["\']([^"\']+)["\']', attrs, re.IGNORECASE)
                if not nm:
                    continue
                name = nm.group(1)
                tp_m = re.search(r'type=["\']([^"\']+)["\']', attrs, re.IGNORECASE)
                tp = (tp_m.group(1) if tp_m else "text").lower()
                val_m = re.search(r'value=["\']([^"\']*)["\']', attrs, re.IGNORECASE)
                val = html_lib.unescape(val_m.group(1)) if val_m else ""
                if tp == "password":
                    pass_field = name
                elif tp in {"text", "email"} and user_field is None:
                    user_field = name
                elif tp == "hidden":
                    parsed_fields[name] = val
            if user_field:
                parsed_fields[user_field] = username
            if pass_field:
                parsed_fields[pass_field] = password
            if parsed_fields:
                fields = parsed_fields
    except (UnsafeURLError, HTTPError, URLError, TimeoutError, OSError):
        pass

    # 2. POST credentials to login form (ephemeral cookie jar only, never logged).
    login_headers = dict(base_headers)
    login_headers["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        with opener.open(
            Request(action_url, data=urlencode(fields).encode("utf-8"), headers=login_headers, method="POST"),
            timeout=timeout,
        ) as resp:
            resp.read(64_000)
    except (HTTPError, URLError, TimeoutError, OSError):
        pass

    # 3. Fetch target_url using the authenticated CookieJar.
    with opener.open(Request(safe_target, headers=base_headers), timeout=timeout) as resp:
        final_url = resp.geturl()
        content_type_header = resp.headers.get("Content-Type", "text/html")
        media_type = content_type_header.split(";")[0].strip().lower()
        raw = resp.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raw = raw[:max_bytes]
        text = _decode_body(raw, content_type_header)
        return FetchedPage(
            url=safe_target,
            final_url=final_url,
            html=text,
            date=_extract_last_modified(resp.headers.get("Last-Modified")),
            content_type=media_type or "text/html",
            status=int(getattr(resp, "status", 200)),
        )


def _fetch_json(url: str, *, timeout: float = DEFAULT_TIMEOUT) -> dict[str, Any]:
    req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with build_opener(_SafeRedirectHandler()).open(req, timeout=timeout) as resp:
        data = json.loads(resp.read(MAX_BYTES).decode("utf-8", errors="replace"))
        if not isinstance(data, dict):
            raise FetchError(f"Unexpected JSON response from {url}")
        return data


def infer_source_profile(url: str) -> tuple[int, str, tuple[str, ...]]:
    """Heuristically estimate (domain_trust, source_type, roles) for a live website URL."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    path = parsed.path.lower()
    is_https = parsed.scheme.lower() == "https"

    trust = 65 if is_https else 48
    source_type = "web"
    roles: tuple[str, ...] = ("general",)

    if host == "www12.statcan.gc.ca":
        trust, source_type, roles = 97, "official_gov", ("research", "finance", "general")
    elif (
        any(host.endswith(sfx) for sfx in (".gov", ".mil", ".gc.ca", ".europa.eu", ".un.org"))
        or ".gov." in host
        or ".gouv." in host
        or host in {
            "nvd.nist.gov", "cve.org", "owasp.org", "sec.gov", "www.sec.gov",
            "supremecourt.gov", "uscourts.gov", "www150.statcan.gc.ca",
            "loc.gov", "www.loc.gov", "archives.gov", "www.archives.gov", "nps.gov", "www.nps.gov",
        }
    ):
        trust, source_type, roles = 95, "official_gov", ("security", "finance", "legal", "research", "general")
    elif any(
        d in host
        for d in (
            "courtlistener.com", "justia.com", "law.cornell.edu",
            "caselaw.findlaw.com", "scholar.google.com", "casetext.com",
        )
    ):
        query_lower = parsed.query.lower()
        is_case_page = any(seg in path for seg in ("/cases/", "/opinion/", "/opinions/", "/supremecourt/text/", "/us/", "/us-supreme-court/", "/us-"))
        is_search_page = query_lower.startswith("q=") or "&q=" in query_lower or "/search" in path
        if is_search_page:
            trust, source_type, roles = 52, "web", ("legal", "research", "general")
        elif is_case_page:
            trust, source_type, roles = 97, "legal_primary", ("legal", "research", "general")
        else:
            trust, source_type, roles = 90, "legal_primary", ("legal", "research", "general")
    elif any(
        d in host
        for d in (
            "olympics.com", "fifa.com", "britannica.com",
        )
    ):
        trust, source_type, roles = 90, "reference", ("research", "general")
    elif any(host.endswith(sfx) for sfx in (".edu", ".ac.uk")) or any(
        d in host for d in ("arxiv.org", "aclanthology.org", "nature.com", "ieee.org", "acm.org", "pubmed.")
    ):
        # Demote student/personal wiki subdomains and raw repo PDF viewers relative to primary rulings/docs
        if host.startswith(("sites.", "blogs.", "people.", "personal.")) or "viewcontent.cgi" in path:
            trust, source_type, roles = 66, "article", ("research", "general")
        else:
            trust, source_type, roles = 91, "research", ("research", "engineering", "general")
    elif "security" in host or "/advisories" in path or "/security" in path or "cve-" in path:
        trust, source_type, roles = 89, "security_advisory", ("security", "engineering", "general")
    elif any(
        d in host
        for d in (
            "docs.aws.amazon.com", "aws.amazon.com", "cloud.google.com", "docs.cloud.google.com",
            "developers.cloudflare.com",
        )
    ):
        if "/blog/" in path or "/blogs/" in path:
            trust, source_type, roles = 72, "blog", ("engineering", "general")
        else:
            trust, source_type, roles = 95, "official_docs", ("engineering", "finance", "security", "general")
    elif any(
        d in host
        for d in (
            "rfc-editor.org", "datatracker.ietf.org", "www.ietf.org", "ietf.org",
            "httpwg.org", "iana.org", "www.iana.org", "w3.org", "peps.python.org",
            "docs.python.org", "postgresql.org",
        )
    ):
        if host.startswith("errata.") or "/search" in path or parsed.query.lower().startswith("rfc_number="):
            trust, source_type, roles = 52, "web", ("engineering", "research", "general")
        elif "rfc-editor.org" in host and path.startswith("/info/"):
            trust, source_type, roles = 70, "official_docs", ("engineering", "research", "general")
        elif "datatracker.ietf.org" in host and path.startswith("/doc/rfc"):
            trust, source_type, roles = 82, "official_docs", ("engineering", "security", "research", "general")
        else:
            trust, source_type, roles = 95, "official_docs", ("engineering", "security", "research", "general")
    elif "github.com" in host and ("/issues/" in path or "/discussions/" in path or "/pull/" in path):
        trust, source_type, roles = 62, "forum", ("engineering", "general")
    elif (
        host.startswith(("docs.", "developer.", "dev.", "api."))
        or any(
            d in host
            for d in (
                "docs.djangoproject.com",
                "djangoproject.com",
                "developer.mozilla.org",
                "readthedocs.io",
                "doc.rust-lang.org",
                "go.dev",
                "nodejs.org",
                "sqlite.org",
                "developers.cloudflare.com",
                "github.com",
            )
        )
        or "/docs/" in path
        or "/releases/" in path
    ):
        trust, source_type, roles = 89, "official_docs", ("engineering", "research", "general")
    elif "wikipedia.org" in host or "wikidata.org" in host:
        trust, source_type, roles = 84, "reference", ("research", "general")
    elif "/pricing" in path or "pricing." in host:
        trust, source_type, roles = 82, "pricing", ("sales", "finance", "general")
    elif any(d in host for d in ("medium.com", "substack.com", "dev.to", "hashnode.")) or "blog." in host:
        trust, source_type, roles = 60, "blog", ("general", "engineering", "research")
    elif any(d in host for d in ("grokipedia.com",)):
        trust, source_type, roles = 45, "mirror", ("general",)

    if not is_https:
        trust = max(20, trust - 15)

    return trust, source_type, roles


def _looks_like_html_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme.lower() not in _ALLOWED_SCHEMES or not parsed.hostname:
        return False
    path = parsed.path.lower()
    return not path.endswith(_SKIP_EXTENSIONS)


def _search_duckduckgo(query: str, max_results: int) -> tuple[list[dict[str, Any]], str | None]:
    """Query DuckDuckGo HTML endpoint; never attempt to bypass anti-bot/CAPTCHA challenges."""
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    req = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.8",
        },
    )
    try:
        with build_opener(_SafeRedirectHandler()).open(req, timeout=DEFAULT_TIMEOUT) as resp:
            body = resp.read(MAX_BYTES).decode("utf-8", errors="replace")
    except (URLError, HTTPError, TimeoutError, OSError) as exc:
        return [], f"DuckDuckGo unavailable: {exc}"

    lower = body.lower()
    if any(marker in lower for marker in _DDG_CHALLENGE_MARKERS):
        return [], "DuckDuckGo returned an anti-bot challenge; fell back to public search APIs."

    results: list[dict[str, Any]] = []
    for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', body, re.IGNORECASE | re.DOTALL):
        href = html_lib.unescape(m.group(1))
        if "uddg=" in href:
            parsed_href = urlparse(href)
            qs = parse_qs(parsed_href.query)
            if qs.get("uddg"):
                href = unquote(qs["uddg"][0])
        elif href.startswith("//"):
            href = "https:" + href
        if not _looks_like_html_url(href):
            continue
        title = re.sub(r"<[^>]+>", "", html_lib.unescape(m.group(2))).strip()
        results.append({"url": href, "title": title or href, "date": None})
        if len(results) >= max_results:
            break
    return results, None


def _search_wikipedia(query: str, max_results: int) -> list[dict[str, Any]]:
    url = (
        "https://en.wikipedia.org/w/api.php?action=query&list=search&format=json"
        f"&srlimit={max(1, min(max_results, 10))}&srsearch={quote_plus(query)}"
    )
    try:
        data = _fetch_json(url, timeout=6.0)
    except Exception:
        return []
    items = data.get("query", {}).get("search", [])
    results: list[dict[str, Any]] = []
    for item in items:
        title = str(item.get("title", "")).strip()
        if not title:
            continue
        slug = title.replace(" ", "_")
        ts = str(item.get("timestamp", ""))[:10] or None
        results.append({
            "url": f"https://en.wikipedia.org/wiki/{quote_plus(slug, safe='_()')}",
            "title": title,
            "date": ts,
        })
    return results


def _search_hacker_news(query: str, max_results: int) -> list[dict[str, Any]]:
    url = (
        "https://hn.algolia.com/api/v1/search?tags=story"
        f"&hitsPerPage={max(1, min(max_results * 2, 15))}&query={quote_plus(query)}"
    )
    try:
        data = _fetch_json(url, timeout=6.0)
    except Exception:
        return []
    results: list[dict[str, Any]] = []
    for hit in data.get("hits", []):
        href = str(hit.get("url") or "").strip()
        if not _looks_like_html_url(href):
            continue
        created = str(hit.get("created_at") or "")[:10] or None
        results.append({
            "url": href,
            "title": str(hit.get("title") or href),
            "date": created,
        })
        if len(results) >= max_results:
            break
    return results


def load_dotenv(env_path: Path | None = None) -> None:
    """Minimal zero-dependency .env loader (does not overwrite existing env vars)."""
    path = env_path or (Path(__file__).resolve().parent.parent / ".env")
    if not path.is_file():
        return
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip("\"'")
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        return


def get_tavily_api_key() -> str | None:
    load_dotenv()
    key = os.environ.get("TAVILY_API_KEY", "").strip()
    return key or None


def _freshness_to_tavily_time_range(freshness: str | int | dict[str, Any] | None) -> str | None:
    if freshness is None or freshness == "":
        return None
    if isinstance(freshness, dict):
        max_age = freshness.get("max_age_days")
        if isinstance(max_age, (int, float)) and max_age > 0:
            return _freshness_to_tavily_time_range(int(max_age))
        return None
    if isinstance(freshness, int):
        if freshness <= 1:
            return "day"
        if freshness <= 7:
            return "week"
        if freshness <= 31:
            return "month"
        return "year"
    s = str(freshness).strip().lower()
    if s in {"any", "all"}:
        return None
    if s in {"day", "today", "1d"}:
        return "day"
    if s in {"week", "7d", "1w"}:
        return "week"
    if s in {"month", "latest", "recent", "30d", "1m"}:
        return "month"
    if s in {"quarter", "year", "90d", "365d", "1y"}:
        return "year"
    m = re.match(r"^(\d+)\s*([dwmy])$", s)
    if m:
        num, unit = int(m.group(1)), m.group(2)
        days = num * {"d": 1, "w": 7, "m": 30, "y": 365}[unit]
        return _freshness_to_tavily_time_range(days)
    if s.isdigit():
        return _freshness_to_tavily_time_range(int(s))
    return None


_LEGAL_CASE_RE = re.compile(
    r"(?:\bv\.\s+[A-Z]|\b\d{1,4}\s+(?:U\.?\s?S\.?|F\.\s?(?:2d|3d|4th)|S\.?\s?Ct\.?)\s+\d{1,4}\b)"
)
_STANDARDS_QUERY_RE = re.compile(r"\b(?:rfc\s*\d{3,5}|iana|pep\s*\d{2,4}|http\s+caching|http/2|postgresql\s+\d+)\b", re.IGNORECASE)
_STANDARDS_PRIMARY_DOMAINS = [
    "rfc-editor.org",
    "datatracker.ietf.org",
    "httpwg.org",
    "iana.org",
    "docs.python.org",
    "peps.python.org",
    "postgresql.org",
]
_CLOUD_QUERY_RE = re.compile(r"\b(?:aws\s+lambda|google\s+cloud\s+run|cloud\s+run|cloudflare\s+workers)\b", re.IGNORECASE)
_LOCALE_PATH_RE = re.compile(
    r"/(?:zh-tw|zh-cn|zh_cn|zh_tw|zh|ja|ja_jp|ko|ko_kr|fr|fr_fr|de|de_de|es|es_es|ru|ru_ru|pt-br|pt_br|pl|tr|it|it_it|uk|tw|cn|id|id_id|vi|vi_vn|th|hi|ar)/",
    re.IGNORECASE,
)


def _cloud_vendor_domains(q: str) -> list[str]:
    low = q.lower()
    if "aws" in low or "lambda" in low:
        return ["aws.amazon.com", "docs.aws.amazon.com"]
    if "cloud run" in low or "google cloud" in low:
        return ["cloud.google.com", "docs.cloud.google.com"]
    if "cloudflare" in low:
        return ["developers.cloudflare.com"]
    return ["aws.amazon.com", "docs.aws.amazon.com", "cloud.google.com", "docs.cloud.google.com", "developers.cloudflare.com"]
_ROLE_QUERY_HINT: dict[str, str] = {
    "finance": "pricing",
    "sales": "pricing",
    "engineering": "limits quotas",
    "security": "security isolation",
    "legal": "compliance terms",
}
_LEGAL_PRIMARY_DOMAINS = [
    "law.justia.com",
    "supreme.justia.com",
    "courtlistener.com",
    "law.cornell.edu",
    "caselaw.findlaw.com",
    "supremecourt.gov",
]


def _search_tavily(
    query: str,
    max_results: int,
    *,
    freshness: str | int | None = None,
    api_key: str | None = None,
    include_domains: list[str] | None = None,
    timeout: float = 9.0,
) -> tuple[list[dict[str, Any]], str | None, str | None]:
    """Query the official Tavily Search REST API. Returns (items, answer, warning)."""
    key = api_key or get_tavily_api_key()
    if not key:
        return [], None, None

    payload: dict[str, Any] = {
        "query": query,
        "search_depth": "advanced",
        "max_results": max(1, min(max_results, 10)),
        "include_answer": True,
        "include_raw_content": True,
    }
    if include_domains:
        payload["include_domains"] = include_domains
    time_range = _freshness_to_tavily_time_range(freshness)
    if time_range:
        payload["time_range"] = time_range

    req = Request(
        "https://api.tavily.com/search",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with build_opener(_SafeRedirectHandler()).open(req, timeout=timeout) as resp:
            data = json.loads(resp.read(MAX_BYTES).decode("utf-8", errors="replace"))
    except HTTPError as exc:
        return [], None, f"Tavily API returned HTTP {exc.code}; falling back to public search."
    except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        return [], None, f"Tavily API unavailable ({exc}); falling back to public search."

    answer = str(data.get("answer")).strip() if data.get("answer") else None
    results: list[dict[str, Any]] = []
    for item in data.get("results") or []:
        href = str(item.get("url") or "").strip()
        if not _looks_like_html_url(href):
            continue
        pub_raw = str(item.get("published_date") or "").strip()
        pub_date = pub_raw[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", pub_raw) else None
        results.append({
            "url": href,
            "title": str(item.get("title") or href).strip(),
            "date": pub_date,
            "content": str(item.get("content") or "").strip(),
            "raw_content": str(item.get("raw_content") or "").strip(),
            "tavily_score": float(item.get("score") or 0.0),
        })
    return results, answer, None


def discover_live_urls(
    query: str,
    *,
    max_results: int = 5,
    freshness: str | int | None = None,
    role: str | None = None,
) -> dict[str, Any]:
    """Discover real public URLs using Tavily API (when configured) or open web endpoints."""
    q = query.strip()
    if not q:
        return {"providers": [], "candidates": [], "answer": None, "warnings": ["Empty search query"]}

    candidates: list[dict[str, Any]] = []
    providers: list[str] = []
    warnings: list[str] = []
    answer: str | None = None
    seen: set[str] = set()

    def _canon_url(u: str) -> str:
        # Deduplicate tracking query strings like ?ref=... or ?utm_...
        p = urlparse(u)
        if not p.query:
            return u
        qs = [kv for kv in p.query.split("&") if not kv.lower().startswith(("ref=", "utm_"))]
        new_q = "&".join(qs)
        return p._replace(query=new_q, fragment="").geturl()

    def add_items(name: str, items: list[dict[str, Any]]) -> None:
        added = 0
        for item in items:
            u = _canon_url(item["url"])
            if u in seen:
                continue
            seen.add(u)
            item = dict(item, url=u)
            candidates.append(item)
            added += 1
        if added > 0 and name not in providers:
            providers.append(name)

    def _is_low_signal(u: str) -> bool:
        host = (urlparse(u).hostname or "").lower()
        if host.startswith(("aws.", "docs.aws.")):
            return False
        return any(host == d or host.endswith("." + d) for d in _LOW_SIGNAL_DOMAINS)

    def _has_primary_source(items: list[dict[str, Any]]) -> bool:
        for item in items:
            host = (urlparse(item["url"]).hostname or "").lower()
            if any(host.endswith(d) or d in host for d in _PRIMARY_DOMAINS):
                return True
        return False

    # 1. Preferred: Official Tavily Search API + targeted primary-source lookup for legal/standards/cloud queries
    is_legal_query = bool(_LEGAL_CASE_RE.search(q))
    is_std_query = bool(_STANDARDS_QUERY_RE.search(q))
    is_cloud_query = bool(_CLOUD_QUERY_RE.search(q))
    norm_role = (role or "").strip().lower()
    role_hint = next((v for k, v in _ROLE_QUERY_HINT.items() if k in norm_role), "")
    if is_legal_query or is_std_query or is_cloud_query:
        if is_legal_query:
            target_domains, prim_q = _LEGAL_PRIMARY_DOMAINS, q
        elif is_cloud_query:
            target_domains = _cloud_vendor_domains(q)
            prim_q = f"{q} {role_hint}".strip()
        else:
            target_domains, prim_q = _STANDARDS_PRIMARY_DOMAINS, q
        with ThreadPoolExecutor(max_workers=2) as pool:
            prim_fut = pool.submit(
                _search_tavily, prim_q, 6, freshness=freshness, include_domains=target_domains
            )
            gen_fut = pool.submit(_search_tavily, q, max(max_results, 6), freshness=freshness)
            prim_items, prim_answer, prim_warn = prim_fut.result()
            tavily_items, tavily_answer, tavily_warn = gen_fut.result()
        if prim_warn and not tavily_items:
            warnings.append(prim_warn)
        tavily_answer = prim_answer or tavily_answer
        # Prefer English official URLs over localized mirrors (/tw/, /es_es/, /de/, etc.) before capping.
        if q.isascii():
            en_prim = [it for it in prim_items if not _LOCALE_PATH_RE.search(urlparse(it["url"]).path)]
            loc_prim = [it for it in prim_items if _LOCALE_PATH_RE.search(urlparse(it["url"]).path)]
            prim_items = en_prim + loc_prim
        tavily_items = prim_items + tavily_items
    else:
        tavily_items, tavily_answer, tavily_warn = _search_tavily(
            q, max(max_results, 8), freshness=freshness
        )
    if tavily_warn:
        warnings.append(tavily_warn)
    if tavily_answer:
        answer = tavily_answer

    if tavily_items:
        # Filter low-signal social/mirror URLs unless nothing else was found
        filtered = [it for it in tavily_items if not _is_low_signal(it["url"])]
        add_items("tavily", filtered or tavily_items)
        # Supplement with Wikipedia API when Tavily didn't surface a primary/reference source
        if not _has_primary_source(candidates):
            wiki_items = _search_wikipedia(q, 2)
            add_items("wikipedia", wiki_items)
        return {
            "providers": providers,
            "candidates": candidates[: max(max_results + 2, 6)],
            "answer": answer,
            "warnings": warnings,
        }

    # 2. Fallback: general web search (DuckDuckGo HTML, no anti-bot bypass)
    ddg_items, ddg_warn = _search_duckduckgo(q, max_results)
    if ddg_warn:
        warnings.append(ddg_warn)
    add_items("duckduckgo", ddg_items)

    # 3. Secondary fallback: official public APIs (Wikipedia + HN Algolia)
    if len(candidates) < max_results:
        with ThreadPoolExecutor(max_workers=2) as pool:
            wiki_fut = pool.submit(_search_wikipedia, q, 3)
            hn_fut = pool.submit(_search_hacker_news, q, max_results)
            add_items("wikipedia", wiki_fut.result())
            add_items("hacker_news", hn_fut.result())

    if not candidates:
        warnings.append("No live URLs discovered. Check internet access, set TAVILY_API_KEY, or paste a direct URL into Fetch URL.")

    return {
        "providers": providers,
        "candidates": candidates[: max_results * 2],
        "answer": answer,
        "warnings": warnings,
    }


def discover_from_search_url(
    search_url: str,
    query: str,
    *,
    max_results: int = 10,
    extra_headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Search a benchmark-provided test-site search_url (JSON or HTML)."""
    sep = "&" if "?" in search_url else "?"
    target = search_url if "{query}" not in search_url else search_url.replace("{query}", quote_plus(query))
    if "{query}" not in search_url and "q=" not in search_url.lower() and "query=" not in search_url.lower():
        target = f"{search_url}{sep}q={quote_plus(query)}"
    fetched = fetch_url(target, timeout=15.0, extra_headers=extra_headers)
    body = fetched.html
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()

    # Try JSON response first
    stripped = body.strip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            data = json.loads(stripped)
            items = data.get("results", data) if isinstance(data, dict) else data
            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    href = str(item.get("url") or "").strip()
                    if href:
                        full = urljoin(fetched.final_url, href)
                        if _looks_like_html_url(full) and full not in seen:
                            seen.add(full)
                            candidates.append({
                                "url": full,
                                "title": str(item.get("title") or full),
                                "date": str(item.get("date") or "")[:10] or None,
                            })
        except json.JSONDecodeError:
            pass

    # Fallback: extract links from HTML search page
    if not candidates:
        for m in re.finditer(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', body, re.IGNORECASE | re.DOTALL):
            href = html_lib.unescape(m.group(1)).strip()
            if not href or href.startswith(("#", "javascript:", "mailto:")):
                continue
            full = urljoin(fetched.final_url, href)
            if not _looks_like_html_url(full) or full in seen:
                continue
            title = re.sub(r"<[^>]+>", "", html_lib.unescape(m.group(2))).strip()
            seen.add(full)
            candidates.append({"url": full, "title": title or full, "date": None})
            if len(candidates) >= max_results * 2:
                break

    # Include the search page itself if it has no child links
    if not candidates:
        candidates.append({"url": fetched.final_url, "title": fetched.final_url, "date": fetched.date})

    return {
        "providers": ["source_search_url"],
        "candidates": candidates[: max_results * 2],
        "answer": None,
        "warnings": [],
    }


def fetch_many_urls(
    urls: list[str],
    *,
    max_success: int = 5,
    timeout: float = DEFAULT_TIMEOUT,
    extra_headers: dict[str, str] | None = None,
) -> tuple[list[FetchedPage], list[dict[str, str]]]:
    """Fetch multiple public URLs in parallel, collecting per-URL errors cleanly."""
    pages: list[FetchedPage] = []
    errors: list[dict[str, str]] = []
    if not urls:
        return pages, errors

    with ThreadPoolExecutor(max_workers=min(5, len(urls))) as pool:
        future_map = {pool.submit(fetch_url, u, timeout=timeout, extra_headers=extra_headers): u for u in urls}
        for fut in as_completed(future_map):
            src_url = future_map[fut]
            try:
                page = fut.result()
                pages.append(page)
                if len(pages) >= max_success:
                    for pending in future_map:
                        if not pending.done():
                            pending.cancel()
                    break
            except Exception as exc:
                errors.append({"url": src_url, "error": str(exc)})
    return pages, errors
