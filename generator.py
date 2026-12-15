"""Generate a spec-compliant /llms.txt (llmstxt.org) for any public site. HTTP-only, SSRF-safe.

Pure functions (parse_sitemap_urls, group_pages, render_llms_txt) are unit-testable offline.
"""
from __future__ import annotations

import asyncio
import re
import xml.etree.ElementTree as ET  # nosec B405 - input size capped, entity-free parsing of sitemap only
from urllib.parse import urlparse

import httpx
from extractor import UA, _ssrf_hook, extract_url_to_markdown, validate_public_url

MAX_SITEMAP_BYTES = 2 * 1024 * 1024
SKIP_RE = re.compile(
    r"\.(?:png|jpe?g|gif|svg|webp|pdf|zip|xml|css|js|ico|mp4)$|/(?:tag|tags|author|cart|login|signup|wp-json|feed)(?:/|$)",
    re.I,
)


def parse_sitemap_urls(xml_text: str, limit: int = 500) -> tuple[list[str], list[str]]:
    """Return (page_urls, child_sitemaps) from a sitemap / sitemapindex document."""
    if "<!DOCTYPE" in xml_text[:2000].upper() or "<!ENTITY" in xml_text.upper():
        return [], []
    try:
        root = ET.fromstring(xml_text.encode("utf-8", "ignore")[:MAX_SITEMAP_BYTES])  # nosec B314
    except ET.ParseError:
        return [], []
    pages: list[str] = []
    children: list[str] = []
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag != "loc" or not (el.text or "").strip():
            continue
        loc = el.text.strip()
        parent_is_index = False
        for p in root.iter():
            if p.tag.rsplit("}", 1)[-1] == "sitemap" and el in list(p):
                parent_is_index = True
                break
        (children if parent_is_index else pages).append(loc)
        if len(pages) >= limit:
            break
    return pages, children[:10]


def filter_pages(urls: list[str], host: str, max_pages: int) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for u in urls:
        p = urlparse(u)
        if p.scheme not in ("http", "https") or (p.hostname or "").lower().removeprefix("www.") != host.removeprefix("www."):
            continue
        key = p.path.rstrip("/") or "/"
        if key in seen or SKIP_RE.search(p.path):
            continue
        seen.add(key)
        out.append(u)
    out.sort(key=lambda u: (urlparse(u).path.count("/"), u))  # shallow pages first
    return out[:max_pages]


def group_pages(pages: list[dict]) -> dict[str, list[dict]]:
    """Group {url,title,description} by first path segment."""
    groups: dict[str, list[dict]] = {}
    for pg in pages:
        seg = [s for s in urlparse(pg["url"]).path.split("/") if s]
        name = seg[0].replace("-", " ").replace("_", " ").title() if len(seg) > 1 else "Main"
        groups.setdefault(name, []).append(pg)
    return dict(sorted(groups.items(), key=lambda kv: (kv[0] != "Main", kv[0])))


def _clean(s: str, n: int) -> str:
    return re.sub(r"\s+", " ", s or "").replace("[", "(").replace("]", ")").strip()[:n]


def render_llms_txt(site_name: str, summary: str, groups: dict[str, list[dict]]) -> str:
    lines = [f"# {_clean(site_name, 80) or 'Site'}", ""]
    if summary:
        lines += [f"> {_clean(summary, 300)}", ""]
    for name, items in groups.items():
        lines += [f"## {'Optional' if name.lower() in ('blog', 'news', 'changelog') else name}", ""]
        for it in items:
            title = _clean(it.get("title"), 90) or it["url"]
            desc = _clean(it.get("description"), 160)
            lines.append(f"- [{title}]({it['url']})" + (f": {desc}" if desc else ""))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


async def _get_text(client: httpx.AsyncClient, url: str) -> str:
    ok, clean = validate_public_url(url)
    if not ok:
        return ""
    try:
        r = await client.get(clean)
        return r.text[:MAX_SITEMAP_BYTES] if r.status_code == 200 else ""
    except Exception:
        return ""


async def generate_llms_txt(domain: str, max_pages: int = 25, concurrency: int = 5) -> dict:
    ok, base = validate_public_url(domain)
    if not ok:
        return {"ok": False, "error": base}
    p = urlparse(base)
    origin, host = f"{p.scheme}://{p.netloc}", p.hostname or ""
    max_pages = max(3, min(int(max_pages), 60))
    async with httpx.AsyncClient(
        follow_redirects=True, max_redirects=5, timeout=10, headers={"User-Agent": UA}, event_hooks={"request": [_ssrf_hook]}
    ) as client:
        urls: list[str] = []
        robots = await _get_text(client, f"{origin}/robots.txt")
        sm_urls = re.findall(r"(?im)^sitemap:\s*(\S+)", robots) or [f"{origin}/sitemap.xml"]
        queue = sm_urls[:3]
        for sm in queue:
            pages, kids = parse_sitemap_urls(await _get_text(client, sm))
            urls += pages
            if not pages:
                for kid in kids[:3]:
                    sub, _ = parse_sitemap_urls(await _get_text(client, kid))
                    urls += sub
        source = "sitemap"
        if not urls:
            home = await extract_url_to_markdown(origin, max_chars=2000)
            urls = [lk["url"] if isinstance(lk, dict) else str(lk) for lk in (home.get("links") or [])]
            source = "homepage-links"
    chosen = filter_pages([origin + "/"] + urls, host, max_pages)
    sem = asyncio.Semaphore(max(1, min(concurrency, 8)))

    async def one(u: str) -> dict:
        async with sem:
            r = await extract_url_to_markdown(u, max_chars=800, timeout=10)
        return {"url": u, "title": r.get("title", ""), "description": r.get("description", ""), "ok": r.get("ok", False)}

    pages = [x for x in await asyncio.gather(*(one(u) for u in chosen)) if x["ok"]]
    if not pages:
        return {"ok": False, "error": "no_fetchable_pages", "origin": origin}
    home = next((x for x in pages if urlparse(x["url"]).path in ("", "/")), pages[0])
    name = re.split(r"\s[|\-–—]\s", home["title"] or host)[0] or host
    txt = render_llms_txt(name, home["description"], group_pages([x for x in pages if x is not home] or pages))
    return {"ok": True, "origin": origin, "source": source, "pagesIncluded": len(pages), "llmsTxt": txt}
