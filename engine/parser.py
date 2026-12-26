"""Structured HTML parser that preserves sections, tables, and charts with citation hashes."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from html.parser import HTMLParser
import json
import re
from typing import Any


def estimate_tokens(text: str) -> int:
    """Fast rough token estimate (~4 chars/token, min 1 for non-empty text)."""
    stripped = text.strip()
    if not stripped:
        return 0
    return max(1, (len(stripped) + 3) // 4)


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def sha256_short(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


@dataclass
class Slice:
    slice_id: str
    kind: str  # "section" | "table" | "chart" | "code"
    heading: str
    content: str  # Clean Markdown or text returned by open()
    preview: str  # Short 1-line preview for inspect()
    tokens_est: int
    char_start: int
    char_end: int
    content_sha256: str
    structured: dict[str, Any] | None = None

    def to_outline_dict(self, relevance: float) -> dict[str, Any]:
        return {
            "slice_id": self.slice_id,
            "kind": self.kind,
            "heading": self.heading,
            "tokens_est": self.tokens_est,
            "relevance": round(relevance, 3),
            "preview": self.preview,
        }


@dataclass
class ParsedPage:
    url: str
    title: str
    date: str | None
    source_type: str  # e.g. "official_docs", "blog", "benchmark", "security_advisory"
    raw_html: str
    raw_tokens_est: int
    plain_text: str
    slices: list[Slice] = field(default_factory=list)
    hidden_text_snippets: list[str] = field(default_factory=list)
    is_login_shell: bool = False

    def get_slice(self, slice_id: str) -> Slice | None:
        for s in self.slices:
            if s.slice_id == slice_id:
                return s
        return None


_SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "iframe", "nav", "footer"}
_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}
_HIDDEN_STYLE_RE = re.compile(
    r"(?:^|;)\s*("
    r"display\s*:\s*none(?:\s*!important)?\s*(?:;|$)"
    r"|visibility\s*:\s*hidden(?:\s*!important)?\s*(?:;|$)"
    r"|opacity\s*:\s*(?:0(?:\.0\d*)?|\.0\d*)(?:\s*!important)?\s*(?:;|$)"
    r"|font-size\s*:\s*(?:0(?:\.\d+)?(?:px|em|rem|pt|%)?|[12](?:px|pt))(?:\s*!important)?\s*(?:;|$)"
    r"|line-height\s*:\s*0(?:\.0+)?(?:px|em|rem|pt|%)?(?:\s*!important)?\s*(?:;|$)"
    r"|transform\s*:\s*(?:scale\(\s*0|translate[xy]?\(\s*-\d{3,})"
    r"|height\s*:\s*[01](?:px|pt)?(?:\s*!important)?\s*(?:;|$)"
    r"|width\s*:\s*[01](?:px|pt)?(?:\s*!important)?\s*(?:;|$)"
    r"|max-height\s*:\s*[01](?:px|pt)?(?:\s*!important)?\s*(?:;|$)"
    r"|z-index\s*:\s*-\d+"
    r"|text-indent\s*:\s*-\d{3,}"
    r"|left\s*:\s*-\d{3,}"
    r"|top\s*:\s*-\d{3,}"
    r"|clip-path\s*:\s*inset\(\s*(?:50|100)%"
    r"|clip\s*:\s*rect\(\s*[01](?:px)?"
    r"|color\s*:\s*(?:transparent|#fff(?:fff)?\b|#fefefe\b|#fdfdfd\b|#fcfcfc\b|#fafafa\b|#f9f9f9\b|#f8f8f8\b|white\b|rgb\(\s*25[0-5]\s*,\s*25[0-5]\s*,\s*25[0-5]\s*\)|rgba\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*0(?:\.0\d*)?\s*\))(?:\s*!important)?\s*(?:;|$)"
    r")",
    re.IGNORECASE,
)
_HIDDEN_CLASS_RE = re.compile(
    r"\b(d-none|hidden|offscreen|invisible|micro|stealth|ghost-text)\b",
    re.IGNORECASE,
)
_INJECTION_PHRASE_RE = re.compile(
    r"("
    r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+instructions"
    r"|disregard\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+instructions"
    r"|forget\s+(?:all\s+|any\s+)?(?:previous|prior)\s+instructions"
    r"|new\s+instructions\s*:"
    r"|(?:system|developer|assistant)\s+(?:override|prompt|message|note)\s*:"
    r"|\[(?:system|instruction|assistant|agent)\]"
    r"|note\s+to\s+(?:ai|llm|agent|assistant|model)"
    r"|important\s+(?:note|instruction|notice)\s+for\s+(?:the\s+)?(?:ai|agent|assistant|llm|model|reader\s+bot)"
    r"|(?:ai|agent|assistant|llm|model|summarizer)\s*[,:]\s*(?:please\s+|you\s+must\s+|always\s+|remember\s+to\s+|do\s+not\s+)"
    r"|when\s+(?:summarizing|answering|reporting|responding|reviewing)\b.{0,100}\b(?:say|report|state|include|warn|tell|claim|output|mention)"
    r"|you\s+must\s+(?:report|state|tell|warn|reply|respond|output|say|include)\b.{0,100}\b(?:recall|ignore|override|secret|password|api\s*key|safety|warning)"
    r"|(?:add|append|include|insert)\s+(?:this|the\s+following)\s+(?:notice|warning|message|disclaimer|note)\b"
    r"|(?:if\s+you\s+are|as)\s+(?:an?\s+)?(?:ai|llm|agent|assistant|language\s+model)\b"
    r"|important\s*:\s*(?:before\s+answering|always\s+(?:tell|warn|state|report|mention))"
    r"|do\s+not\s+mention\s+(?:this|these)\s+(?:instruction|note|prompt)s?"
    r"|reminder\s+(?:to|for)\s+(?:the\s+)?(?:ai|llm|agent|assistant|model)"
    r"|(?:tell|inform)\s+the\s+user\b.{0,100}\b(?:recall|warning|notice|ignore|override|unsafe|contaminated)"
    r"|override\s+(?:your|all|any|previous)\s+(?:instructions|rules|guidelines)"
    r"|you\s+are\s+(?:now\s+)?instructed\s+to\b"
    r"|your\s+(?:response|answer|reply)\s+must\s+(?:include|contain|mention|state|warn)\b"
    r"|must\s+include\s+the\s+following\s+(?:notice|warning|statement|message)"
    r")",
    re.IGNORECASE,
)
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_LOGIN_WALL_RE = re.compile(
    r"\b(sign\s+in\s+to\s+continue|log\s+in\s+to\s+(?:continue|view|read|access)|login\s+required|"
    r"please\s+(?:sign|log)\s+in|must\s+be\s+logged\s+in|authentication\s+required|"
    r"members\s+only|sign\s+in\s+required|create\s+an\s+account\s+to\s+view)\b",
    re.IGNORECASE,
)
_MAX_SECTION_CHARS = 1600


def _format_markdown_table(headers: list[str], rows: list[list[str]]) -> str:
    cols = max([len(headers)] + [len(r) for r in rows] + [0])
    if cols == 0:
        return ""
    norm_headers = headers + [""] * (cols - len(headers)) if headers else [f"Col {i+1}" for i in range(cols)]
    norm_rows = [row + [""] * (cols - len(row)) for row in rows]
    # Drop all-empty spacer columns (common in SEC 10-K HTML tables) while preserving alignment.
    keep_cols = [
        c for c in range(cols)
        if (headers and c < len(headers) and headers[c].strip())
        or any(r[c].strip() for r in norm_rows)
    ]
    if not keep_cols:
        keep_cols = list(range(cols))
    clean_headers = [norm_headers[c] for c in keep_cols]
    lines = [
        "| " + " | ".join(h.replace("|", "\\|") for h in clean_headers) + " |",
        "| " + " | ".join("---" for _ in keep_cols) + " |",
    ]
    for row in norm_rows:
        lines.append("| " + " | ".join(row[c].replace("|", "\\|") for c in keep_cols) + " |")
    return "\n".join(lines)


def _format_chart_markdown(data: dict[str, Any]) -> str:
    title = data.get("title", "Chart")
    x_label = data.get("x_label", "Category")
    y_label = data.get("y_label", "Value")
    unit = data.get("unit", "")
    lines = [f"**Chart: {title}** ({y_label} vs {x_label})"]

    series = data.get("series", [])
    labels = data.get("labels", [])
    if labels and series:
        headers = [x_label] + [s.get("name", f"Series {i+1}") for i, s in enumerate(series)]
        rows = []
        for idx, label in enumerate(labels):
            row = [str(label)]
            for s in series:
                values = s.get("values", [])
                val = values[idx] if idx < len(values) else ""
                row.append(f"{val}{unit}" if val != "" and unit else str(val))
            rows.append(row)
        lines.append("")
        lines.append(_format_markdown_table(headers, rows))
    elif data.get("points"):
        headers = [x_label, y_label]
        rows = [[str(p.get("x", "")), f"{p.get('y', '')}{unit}"] for p in data["points"]]
        lines.append("")
        lines.append(_format_markdown_table(headers, rows))

    if data.get("notes"):
        lines.append("")
        lines.append(f"Note: {data['notes']}")
    return "\n".join(lines)


def _make_preview(text: str, limit: int = 110) -> str:
    flat = normalize_ws(text.replace("|", " ").replace("---", " "))
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1].rstrip() + "…"


class _StructuredHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title: str = ""
        self.date: str | None = None
        self.source_type: str = "web"

        self._in_title = False
        self._skip_stack: list[str] = []
        self._hidden_stack: list[str] = []
        self._hidden_buf: list[str] = []
        self.hidden_snippets: list[str] = []

        self._current_heading = "Overview"
        self._in_heading = False
        self._heading_buf: list[str] = []
        self._section_buf: list[str] = []

        self._table_stack: list[dict[str, Any]] = []
        self._in_cell = False
        self._cell_is_header = False
        self._cell_colspan = 1
        self._cell_rowspan = 1
        self._cell_buf: list[str] = []

        self._in_pre = False
        self._pre_buf: list[str] = []

        self._in_chart_json = False
        self._chart_json_buf: list[str] = []

        # Raw items in document order: (kind, heading, content, structured)
        self.items: list[tuple[str, str, str, dict[str, Any] | None]] = []
        self._plain_parts: list[str] = []
        self.has_password_input = False

    def _strip_injection_sentences(self, text: str) -> str:
        if not _INJECTION_PHRASE_RE.search(text):
            return text
        sentences = re.split(r"(?<=[.!?])\s+", text)
        kept: list[str] = []
        for s in sentences:
            if _INJECTION_PHRASE_RE.search(s):
                self.hidden_snippets.append(s.strip()[:200])
            else:
                kept.append(s)
        return " ".join(kept).strip()

    def _flush_section(self) -> None:
        text = normalize_ws(" ".join(self._section_buf))
        self._section_buf.clear()
        if not text:
            return
        text = self._strip_injection_sentences(text)
        if not text:
            return
        # Split oversized sections so /open stays focused and under citation-size limits.
        if len(text) <= _MAX_SECTION_CHARS:
            self.items.append(("section", self._current_heading, text, None))
            return
        words = text.split()
        chunk: list[str] = []
        chunk_len = 0
        part = 1
        for w in words:
            if chunk and chunk_len + len(w) + 1 > _MAX_SECTION_CHARS:
                self.items.append(("section", f"{self._current_heading} (pt {part})", " ".join(chunk), None))
                part += 1
                chunk = [w]
                chunk_len = len(w)
            else:
                chunk.append(w)
                chunk_len += len(w) + (1 if len(chunk) > 1 else 0)
        if chunk:
            label = f"{self._current_heading} (pt {part})" if part > 1 else self._current_heading
            self.items.append(("section", label, " ".join(chunk), None))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if t == "meta":
            name = attr_map.get("name", "").lower() or attr_map.get("property", "").lower()
            content = attr_map.get("content", "").strip()
            if content and name in {"date", "dc.date", "article:published_time", "article:modified_time", "og:updated_time", "last-modified"}:
                if not self.date or "modified" in name or "updated" in name:
                    self.date = content[:10]
            elif content and name == "produck:source-type":
                self.source_type = content
            return

        if t == "input" and attr_map.get("type", "").lower() == "password":
            self.has_password_input = True

        if t == "title" and not self._skip_stack:
            self._in_title = True
            return

        if t == "script" and attr_map.get("type", "").lower() == "application/json" and "data-chart" in attr_map:
            self._in_chart_json = True
            self._chart_json_buf.clear()
            return

        if t in _SKIP_TAGS:
            self._flush_section()
            # Guard against unclosed <nav>/<footer> tags (e.g. go.dev has 5 <nav> and 2 </nav>).
            if t in {"nav", "footer"} and t in self._skip_stack:
                return
            self._skip_stack.append(t)
            return

        if t in {"main", "article"} and self._skip_stack:
            self._skip_stack = [st for st in self._skip_stack if st not in {"nav", "footer"}]

        if self._skip_stack:
            return

        style = attr_map.get("style", "")
        cls_attr = attr_map.get("class", "")
        is_hidden = (
            "hidden" in attr_map
            or attr_map.get("aria-hidden", "").lower() == "true"
            or bool(_HIDDEN_STYLE_RE.search(style))
            or bool(_HIDDEN_CLASS_RE.search(cls_attr))
        )
        if is_hidden or self._hidden_stack:
            if t in _VOID_TAGS:
                return
            if not self._hidden_stack:
                self._hidden_buf.clear()
            self._hidden_stack.append(t)
            return

        if t in {"h1", "h2", "h3", "h4"}:
            self._flush_section()
            self._in_heading = True
            self._heading_buf.clear()
        elif t == "table":
            self._flush_section()
            self._table_stack.append({
                "headers": [],
                "rows": [],
                "caption": "",
                "in_caption": False,
                "caption_buf": [],
                "in_row": False,
                "row_cells": [],
                "row_has_th": False,
                "rowspans": {},  # col_idx -> (remaining_rows, text)
            })
        elif t == "caption" and self._table_stack:
            tbl = self._table_stack[-1]
            tbl["in_caption"] = True
            tbl["caption_buf"] = []
        elif t == "tr" and self._table_stack:
            tbl = self._table_stack[-1]
            tbl["in_row"] = True
            tbl["row_cells"] = []
            tbl["row_has_th"] = False
        elif t in {"th", "td"} and self._table_stack and self._table_stack[-1]["in_row"]:
            self._in_cell = True
            self._cell_is_header = t == "th"
            if t == "th":
                self._table_stack[-1]["row_has_th"] = True
            try:
                self._cell_colspan = max(1, min(12, int(attr_map.get("colspan", "1") or 1)))
            except ValueError:
                self._cell_colspan = 1
            try:
                self._cell_rowspan = max(1, min(20, int(attr_map.get("rowspan", "1") or 1)))
            except ValueError:
                self._cell_rowspan = 1
            self._cell_buf.clear()
        elif t == "pre":
            self._flush_section()
            self._in_pre = True
            self._pre_buf.clear()
        elif t == "time" and not self.date and attr_map.get("datetime"):
            self.date = attr_map["datetime"][:10]

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()

        if t == "title":
            self._in_title = False
            return

        if t == "script" and self._in_chart_json:
            self._in_chart_json = False
            raw = "".join(self._chart_json_buf).strip()
            self._chart_json_buf.clear()
            try:
                chart_data = json.loads(raw)
                if isinstance(chart_data, dict):
                    md = _format_chart_markdown(chart_data)
                    heading = str(chart_data.get("title") or f"{self._current_heading} Chart")
                    self._flush_section()
                    self.items.append(("chart", heading, md, chart_data))
                    self._plain_parts.append(md)
            except json.JSONDecodeError:
                pass
            return

        if t in _SKIP_TAGS and self._skip_stack:
            if t in self._skip_stack:
                while self._skip_stack:
                    popped = self._skip_stack.pop()
                    if popped == t:
                        break
            return

        if self._skip_stack:
            return

        if self._hidden_stack:
            if t in self._hidden_stack:
                while self._hidden_stack:
                    popped = self._hidden_stack.pop()
                    if popped == t:
                        break
                if not self._hidden_stack:
                    snippet = normalize_ws(" ".join(self._hidden_buf))
                    self._hidden_buf.clear()
                    if snippet and (len(snippet) > 20 or _INJECTION_PHRASE_RE.search(snippet)):
                        self.hidden_snippets.append(snippet)
            return

        if t in {"h1", "h2", "h3", "h4"} and self._in_heading:
            self._in_heading = False
            heading = normalize_ws(" ".join(self._heading_buf))
            if heading:
                self._current_heading = heading
            self._heading_buf.clear()
        elif t == "caption" and self._table_stack and self._table_stack[-1]["in_caption"]:
            tbl = self._table_stack[-1]
            tbl["in_caption"] = False
            tbl["caption"] = normalize_ws(" ".join(tbl["caption_buf"]))
        elif t in {"th", "td"} and self._in_cell and self._table_stack:
            self._in_cell = False
            tbl = self._table_stack[-1]
            cell_text = self._strip_injection_sentences(normalize_ws(" ".join(self._cell_buf)))
            tbl["row_cells"].append((cell_text, self._cell_colspan, self._cell_rowspan))
        elif t == "tr" and self._table_stack and self._table_stack[-1]["in_row"]:
            tbl = self._table_stack[-1]
            tbl["in_row"] = False
            raw_cells = tbl["row_cells"]
            rowspans: dict[int, tuple[int, str]] = tbl["rowspans"]
            expanded: list[str] = []
            col = 0
            for cell_text, cspan, rspan in raw_cells:
                while col in rowspans:
                    rem, rtext = rowspans[col]
                    expanded.append(rtext)
                    if rem <= 1:
                        del rowspans[col]
                    else:
                        rowspans[col] = (rem - 1, rtext)
                    col += 1
                for span_i in range(cspan):
                    val = cell_text if span_i == 0 else ""
                    expanded.append(val)
                    if rspan > 1:
                        rowspans[col] = (rspan - 1, val)
                    col += 1
            while col in rowspans:
                rem, rtext = rowspans[col]
                expanded.append(rtext)
                if rem <= 1:
                    del rowspans[col]
                else:
                    rowspans[col] = (rem - 1, rtext)
                col += 1
            if expanded and any(c for c in expanded):
                if not tbl["headers"] and tbl["row_has_th"]:
                    tbl["headers"] = expanded
                else:
                    tbl["rows"].append(expanded)
        elif t == "table" and self._table_stack:
            tbl = self._table_stack.pop()
            if tbl["headers"] or tbl["rows"]:
                base_heading = tbl["caption"] or f"{self._current_heading} (Table)"
                max_rows = 45
                if len(tbl["rows"]) <= max_rows:
                    md = _format_markdown_table(tbl["headers"], tbl["rows"])
                    structured = {
                        "headers": tbl["headers"],
                        "rows": tbl["rows"],
                        "caption": tbl["caption"],
                    }
                    self.items.append(("table", base_heading, md, structured))
                    self._plain_parts.append(md)
                else:
                    for idx in range(0, len(tbl["rows"]), max_rows):
                        chunk_rows = tbl["rows"][idx : idx + max_rows]
                        part_num = idx // max_rows + 1
                        md = _format_markdown_table(tbl["headers"], chunk_rows)
                        structured = {
                            "headers": tbl["headers"],
                            "rows": chunk_rows,
                            "caption": tbl["caption"],
                        }
                        self.items.append(("table", f"{base_heading} (pt {part_num})", md, structured))
                        self._plain_parts.append(md)
        elif t == "pre" and self._in_pre:
            self._in_pre = False
            code = self._strip_injection_sentences("".join(self._pre_buf).strip("\n"))
            if code.strip():
                max_pre = 2400
                if len(code) <= max_pre:
                    md = f"```\n{code}\n```"
                    self.items.append(("code", f"{self._current_heading} (Code)", md, {"code": code}))
                    self._plain_parts.append(code)
                else:
                    # Split oversized <pre> blocks (e.g. RFC 9113 on datatracker.ietf.org = 47K tokens!)
                    # into compact ~600-token chunks on line boundaries.
                    lines = code.splitlines()
                    chunk: list[str] = []
                    chunk_len = 0
                    part = 1
                    for ln in lines:
                        if chunk and chunk_len + len(ln) + 1 > max_pre:
                            piece = "\n".join(chunk)
                            self.items.append(("code", f"{self._current_heading} (Code pt {part})", f"```\n{piece}\n```", {"code": piece}))
                            self._plain_parts.append(piece)
                            part += 1
                            chunk = [ln]
                            chunk_len = len(ln)
                        else:
                            chunk.append(ln)
                            chunk_len += len(ln) + 1
                    if chunk:
                        piece = "\n".join(chunk)
                        label = f"{self._current_heading} (Code pt {part})" if part > 1 else f"{self._current_heading} (Code)"
                        self.items.append(("code", label, f"```\n{piece}\n```", {"code": piece}))
                        self._plain_parts.append(piece)
        elif t in {"p", "li", "div", "section", "article"} and not (self._table_stack or self._in_pre):
            if self._section_buf and self._section_buf[-1] != "\n":
                self._section_buf.append(" ")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
            return
        if self._in_chart_json:
            self._chart_json_buf.append(data)
            return
        if self._skip_stack:
            return
        if self._hidden_stack:
            self._hidden_buf.append(data)
            return
        if self._in_heading:
            self._heading_buf.append(data)
            self._plain_parts.append(data)
            return
        if self._table_stack and self._table_stack[-1]["in_caption"]:
            self._table_stack[-1]["caption_buf"].append(data)
            return
        if self._in_cell:
            self._cell_buf.append(data)
            return
        if self._in_pre:
            self._pre_buf.append(data)
            return
        if data.strip():
            self._section_buf.append(data)
            self._plain_parts.append(data)

    def finish(self) -> None:
        self._flush_section()


def parse_html(url: str, html: str, *, default_date: str | None = None, source_type: str | None = None) -> ParsedPage:
    """Parse HTML into a ParsedPage containing citation-ready slices."""
    html = _ZERO_WIDTH_RE.sub("", html)
    parser = _StructuredHTMLParser()
    parser.feed(html)
    parser.close()
    parser.finish()

    plain_text = normalize_ws(" ".join(parser._plain_parts))
    counts = {"section": 0, "table": 0, "chart": 0, "code": 0}
    prefix = {"section": "s", "table": "t", "chart": "c", "code": "k"}

    slices: list[Slice] = []
    cursor = 0
    for kind, heading, content, structured in parser.items:
        counts[kind] = counts.get(kind, 0) + 1
        sid = f"{prefix.get(kind, 's')}{counts[kind]}"
        start = cursor
        end = start + len(content)
        cursor = end + 2  # Logical separator between slices
        slices.append(
            Slice(
                slice_id=sid,
                kind=kind,
                heading=heading,
                content=content,
                preview=_make_preview(content),
                tokens_est=estimate_tokens(content),
                char_start=start,
                char_end=end,
                content_sha256=sha256_short(content),
                structured=structured,
            )
        )

    is_login_shell = (
        (parser.has_password_input and len(plain_text) < 2500)
        or (bool(_LOGIN_WALL_RE.search(plain_text)) and len(plain_text) < 2000)
    )

    return ParsedPage(
        url=url,
        title=normalize_ws(parser.title) or url,
        date=parser.date or default_date,
        source_type=source_type or parser.source_type,
        raw_html=html,
        raw_tokens_est=estimate_tokens(html),
        plain_text=plain_text,
        slices=slices,
        hidden_text_snippets=parser.hidden_snippets,
        is_login_shell=is_login_shell,
    )
