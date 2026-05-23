# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""hn — Hacker News research CLI for AI agents.

Two subcommands: `search` and `thread`. Compact JSON by default; `--pretty` for humans.
Backed by the Algolia HN Search API (no auth required).
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

SEARCH_URL = "https://hn.algolia.com/api/v1/search"
SEARCH_BY_DATE_URL = "https://hn.algolia.com/api/v1/search_by_date"
ITEMS_URL = "https://hn.algolia.com/api/v1/items/{id}"

USER_AGENT = "hn-search-cli/0.1 (+https://github.com/anthropics/claude-code)"
HTTP_TIMEOUT = 15

DEFAULT_SEARCH_FIELDS = (
    "objectID,title,story_title,author,points,num_comments,created_at_i,url,"
    "story_text,comment_text,story_id,parent_id"
)

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_DURATION_RE = re.compile(r"^\s*(\d+)\s*([smhdwy])\s*$", re.IGNORECASE)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def die(msg: str, status: int = 1, extra: dict | None = None) -> None:
    payload = {"error": msg, "status": status}
    if extra:
        payload.update(extra)
    print(json.dumps(payload, separators=(",", ":")), file=sys.stderr)
    sys.exit(status)


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        die(message, status=7)


def parse_duration(s: str) -> int:
    """Parse a duration or absolute date into a Unix epoch (seconds).

    Accepts:
      - Relative: "30s", "24h", "7d", "2w", "3m", "1y" (m = 30d, y = 365d).
      - Absolute: "YYYY-MM-DD" (interpreted as UTC midnight).
      - Bare integer: treated as already an epoch.
    """
    s = s.strip()
    if s.isdigit():
        return int(s)
    if _DATE_RE.match(s):
        try:
            dt = datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            raise ValueError(f"invalid date: {s!r} (expected YYYY-MM-DD)") from None
        return int(dt.timestamp())
    m = _DURATION_RE.match(s)
    if not m:
        raise ValueError(f"invalid duration: {s!r} (try '7d', '24h', '2024-01-01')")
    n = int(m.group(1))
    unit = m.group(2).lower()
    mult = {"s": 1, "m": 60 * 60 * 24 * 30, "h": 3600, "d": 86400, "w": 604800, "y": 86400 * 365}
    # 'm' is ambiguous (minute vs month). Per CLI convention here, m = month (30d).
    # Use 'h' for hours (already handled) and don't expose 'min'.
    return int(time.time()) - n * mult[unit]


def clean_html(text: str | None) -> str | None:
    if text is None:
        return None
    stripped = _TAG_RE.sub(" ", text)
    decoded = html.unescape(stripped)
    return _WS_RE.sub(" ", decoded).strip()


def http_get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            data = resp.read()
        return json.loads(data.decode("utf-8"))
    except urllib.error.HTTPError as e:
        die(f"HTTP {e.code} from {url}", status=2, extra={"reason": e.reason})
    except urllib.error.URLError as e:
        die(f"network error: {e.reason}", status=3)
    except json.JSONDecodeError as e:
        die(f"invalid JSON from {url}: {e}", status=4)


# ----- search -----

def build_search_url(args: argparse.Namespace) -> str:
    params: list[tuple[str, str]] = []
    if args.query:
        params.append(("query", args.query))
    if args.tag:
        # Algolia syntax: tags=story,author_pg  → AND; (a,b) → OR. We AND by default.
        params.append(("tags", ",".join(args.tag)))
    numeric: list[str] = []
    if args.since:
        numeric.append(f"created_at_i>{parse_duration(args.since)}")
    if args.until:
        numeric.append(f"created_at_i<{parse_duration(args.until)}")
    if args.min_points is not None:
        numeric.append(f"points>={args.min_points}")
    if args.min_comments is not None:
        numeric.append(f"num_comments>={args.min_comments}")
    if numeric:
        params.append(("numericFilters", ",".join(numeric)))
    params.append(("hitsPerPage", str(min(max(args.limit, 1), 100))))
    if args.page:
        params.append(("page", str(args.page)))

    sort = args.sort or ("relevance" if args.query else "date")
    base = SEARCH_BY_DATE_URL if sort == "date" else SEARCH_URL
    return f"{base}?{urllib.parse.urlencode(params)}"


def validate_args(args: argparse.Namespace) -> None:
    """Validate value ranges that argparse cannot express cleanly as JSON errors."""
    for name in (
        "page",
        "min_points",
        "min_comments",
        "depth",
        "max_comments",
        "min_score",
        "top",
    ):
        if hasattr(args, name):
            value = getattr(args, name)
            if value is not None and value < 0:
                die(f"--{name.replace('_', '-')} must be >= 0", status=7)


def trim_hit(hit: dict, fields: list[str], strip_html: bool) -> dict:
    out: dict = {}
    for f in fields:
        if f in hit:
            v = hit[f]
            if strip_html and f in ("story_text", "comment_text", "title") and isinstance(v, str):
                v = clean_html(v)
            out[f] = v
    return out


def cmd_search(args: argparse.Namespace) -> dict:
    url = build_search_url(args)
    raw = http_get_json(url)
    fields = [f.strip() for f in args.fields.split(",") if f.strip()] if args.fields else None
    hits = raw.get("hits", [])
    if fields:
        hits = [trim_hit(h, fields, not args.no_strip_html) for h in hits]
    elif not args.no_strip_html:
        for h in hits:
            for k in ("story_text", "comment_text", "title"):
                if isinstance(h.get(k), str):
                    h[k] = clean_html(h[k])
    return {
        "total": raw.get("nbHits", len(hits)),
        "page": raw.get("page", 0),
        "nb_pages": raw.get("nbPages", 1),
        "query_url": url,
        "hits": hits,
    }


def render_pretty_search(result: dict) -> str:
    lines = [f"{result['total']} hits  (page {result['page']+1}/{result['nb_pages']})", ""]
    for h in result["hits"]:
        title = h.get("title") or h.get("story_title") or "(no title)"
        pts = h.get("points")
        nc = h.get("num_comments")
        author = h.get("author", "?")
        oid = h.get("objectID", "?")
        url = h.get("url") or f"https://news.ycombinator.com/item?id={oid}"
        meta = []
        if pts is not None:
            meta.append(f"{pts}pts")
        if nc is not None:
            meta.append(f"{nc}c")
        meta.append(f"by {author}")
        meta.append(f"id={oid}")
        lines.append(f"• {title}")
        lines.append(f"  {' · '.join(meta)}")
        lines.append(f"  {url}")
        text = h.get("story_text") or h.get("comment_text")
        if text:
            snippet = text if len(text) < 240 else text[:237] + "..."
            lines.append(f"  {snippet}")
        lines.append("")
    return "\n".join(lines).rstrip()


# ----- thread -----

_URL_ID_RE = re.compile(r"[?&]id=(\d+)")


def resolve_item_id(arg: str) -> str:
    m = _URL_ID_RE.search(arg)
    if m:
        return m.group(1)
    if arg.isdigit():
        return arg
    die(f"could not extract item ID from {arg!r} (expected numeric ID or HN item URL)", status=5)


def clean_node(node: dict, strip_html: bool) -> None:
    if strip_html:
        for k in ("text", "title"):
            if isinstance(node.get(k), str):
                node[k] = clean_html(node[k])


def count_descendants(node: dict) -> int:
    n = 0
    for c in node.get("children") or []:
        n += 1 + count_descendants(c)
    return n


def prune_tree(
    node: dict,
    depth: int | None,
    min_score: int | None,
    strict: bool,
    strip_html: bool,
    current_depth: int = 0,
) -> dict:
    clean_node(node, strip_html)
    children = node.get("children") or []
    if depth is not None and current_depth >= depth:
        node["children"] = []
        return node

    kept: list[dict] = []
    for c in children:
        if min_score is not None:
            pts = c.get("points")
            if pts is None:
                if strict:
                    continue
            elif pts < min_score:
                continue
        kept.append(prune_tree(c, depth, min_score, strict, strip_html, current_depth + 1))
    node["children"] = kept
    return node


def cap_total_comments(root: dict, max_comments: int) -> None:
    """BFS-cap comments to keep ~max_comments total, preserving structure near the top."""
    if max_comments <= 0:
        root["children"] = []
        return
    queue: list[dict] = list(root.get("children") or [])
    visited: list[dict] = []
    while queue and len(visited) < max_comments:
        n = queue.pop(0)
        visited.append(n)
        queue.extend(n.get("children") or [])
    keep_ids = {id(n) for n in visited}

    def walk(n: dict) -> None:
        n["children"] = [c for c in (n.get("children") or []) if id(c) in keep_ids]
        for c in n["children"]:
            walk(c)

    walk(root)


def keep_top_branches(root: dict, top: int) -> None:
    children = root.get("children") or []
    children.sort(key=lambda c: (1 + count_descendants(c)), reverse=True)
    root["children"] = children[:top]


def cmd_thread(args: argparse.Namespace) -> dict:
    item_id = resolve_item_id(args.item)
    url = ITEMS_URL.format(id=item_id)
    raw = http_get_json(url)
    if not isinstance(raw, dict) or "id" not in raw:
        die(f"item {item_id} not found", status=6)

    strip_html = not args.no_strip_html
    root = prune_tree(raw, args.depth, args.min_score, args.strict, strip_html)
    if args.top is not None:
        keep_top_branches(root, args.top)
    if args.max_comments is not None:
        cap_total_comments(root, args.max_comments)
    return root


def render_pretty_thread(node: dict, indent: int = 0, out: list | None = None) -> str:
    if out is None:
        out = []
    pad = "  " * indent
    if indent == 0:
        title = node.get("title") or "(no title)"
        author = node.get("author", "?")
        pts = node.get("points")
        nc = count_descendants(node)
        url = node.get("url") or f"https://news.ycombinator.com/item?id={node.get('id')}"
        meta = []
        if pts is not None:
            meta.append(f"{pts}pts")
        meta.append(f"{nc} comments shown")
        meta.append(f"by {author}")
        out.append(f"# {title}")
        out.append(f"{' · '.join(meta)}")
        out.append(f"{url}")
        if node.get("text"):
            out.append("")
            out.append(node["text"])
        out.append("")
    else:
        author = node.get("author", "?")
        pts = node.get("points")
        head = f"{pad}• {author}"
        if pts is not None:
            head += f" ({pts}pts)"
        out.append(head)
        text = node.get("text") or "[deleted]"
        for line in text.splitlines() or [text]:
            out.append(f"{pad}  {line}")
        out.append("")
    for c in node.get("children") or []:
        render_pretty_thread(c, indent + 1, out)
    return "\n".join(out).rstrip()


# ----- argparse -----

def build_parser() -> argparse.ArgumentParser:
    p = JsonArgumentParser(
        prog="hn",
        description="Hacker News research CLI for AI agents. Algolia-backed, no auth.",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("search", help="search stories/comments with filters")
    s.add_argument("query", nargs="?", default=None, help="optional full-text query")
    s.add_argument("--tag", action="append", default=[],
                   help="repeatable: story, comment, ask_hn, show_hn, poll, job, front_page, author_<u>, story_<id>")
    s.add_argument("--sort", choices=["relevance", "date"], default=None,
                   help="default: relevance if query else date")
    s.add_argument("--since", help="lower time bound: '7d', '24h', '2024-01-01'")
    s.add_argument("--until", help="upper time bound, same syntax as --since")
    s.add_argument("--min-points", type=int, default=None)
    s.add_argument("--min-comments", type=int, default=None)
    s.add_argument("--limit", type=int, default=20, help="hits per page (1-100, default 20)")
    s.add_argument("--page", type=int, default=0)
    s.add_argument("--fields", default=DEFAULT_SEARCH_FIELDS,
                   help=f"comma-separated fields to keep (default: {DEFAULT_SEARCH_FIELDS}); 'all' for full hit")
    s.add_argument("--no-strip-html", action="store_true",
                   help="keep raw HTML in text fields (default: strip)")
    s.add_argument("--pretty", action="store_true", help="human-readable output instead of JSON")

    t = sub.add_parser("thread", help="fetch full discussion (story + nested comments)")
    t.add_argument("item", help="numeric item ID or news.ycombinator.com/item?id=N URL")
    t.add_argument("--depth", type=int, default=None, help="max comment nesting depth (default: unlimited)")
    t.add_argument("--max-comments", type=int, default=None, help="cap total comments returned (BFS)")
    t.add_argument("--min-score", type=int, default=None,
                   help="drop comments with points<N; null-point comments are kept unless --strict")
    t.add_argument("--strict", action="store_true",
                   help="with --min-score, also drop comments whose points are null")
    t.add_argument("--top", type=int, default=None,
                   help="keep only the top-N branches by descendant count")
    t.add_argument("--no-strip-html", action="store_true")
    t.add_argument("--pretty", action="store_true")
    return p


def main(argv: list[str] | None = None) -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass
    args = build_parser().parse_args(argv)
    validate_args(args)
    if args.cmd == "search":
        if args.fields and args.fields.strip().lower() == "all":
            args.fields = None
        try:
            result = cmd_search(args)
        except ValueError as e:
            die(str(e), status=7)
        if args.pretty:
            print(render_pretty_search(result))
        else:
            print(json.dumps(result, separators=(",", ":"), ensure_ascii=False))
    elif args.cmd == "thread":
        result = cmd_thread(args)
        if args.pretty:
            print(render_pretty_thread(result))
        else:
            print(json.dumps(result, separators=(",", ":"), ensure_ascii=False))


if __name__ == "__main__":
    main()
