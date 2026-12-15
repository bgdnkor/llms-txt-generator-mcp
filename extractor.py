"""SSRF-hardened URL-to-Clean-Markdown & structured metadata extractor for AI agents.

Uses httpx with redirect-SSRF protection, trafilatura for main-content Markdown extraction,
and BeautifulSoup fallback for docs/landing pages.
"""
from __future__ import annotations

import ipaddress
import json
import re
import socket
from urllib.parse import urljoin, urlparse

import httpx
import trafilatura
from bs4 import BeautifulSoup

UA = "AIReadinessExtractor/3.0 (+https://llmstxt.org)"
MAX_HTML_BYTES = 2_000_000
DEFAULT_MAX_CHARS = 24_000
MAX_CHARS_LIMIT = 60_000
BLOCKED_HOST_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home", ".arpa")
BLOCKED_HOSTS = {"localhost", "paw-searxng", "metadata.google.internal"}
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")


def _is_public_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str.strip("[]"))
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
            return False
        return ip.is_global and not (
            ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved
        )
    except ValueError:
        return False


def validate_public_url(raw: str, resolve_dns: bool = True) -> tuple[bool, str]:
    """Validate and normalize an http(s) URL, blocking private IPs and internal hostnames."""
    s = (raw or "").strip()
    if not s or len(s) > 2048:
        return False, "invalid_url"
    if "://" not in s:
        s = "https://" + s
    parsed = urlparse(s)
    if parsed.scheme not in ("http", "https"):
        return False, "unsupported_scheme"
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or "." not in host or host in BLOCKED_HOSTS or any(host.endswith(sfx) for sfx in BLOCKED_HOST_SUFFIXES):
        return False, "blocked_host"
    try:
        ipaddress.ip_address(host.strip("[]"))
        if not _is_public_ip(host.strip("[]")):
            return False, "private_ip_blocked"
        return True, s
    except ValueError:
        pass
    if not re.match(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$", host):
        return False, "invalid_hostname"
    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
            ips = {info[4][0] for info in infos if info[4]}
            if ips and any(not _is_public_ip(ip) for ip in ips):
                return False, "resolves_to_private_ip"
        except OSError:
            pass
    return True, s


async def _ssrf_hook(request: httpx.Request) -> None:
    ok, reason = validate_public_url(str(request.url), resolve_dns=True)
    if not ok:
        raise httpx.ConnectError(f"SSRF blocked: {reason}")


def _extract_jsonld_types(soup: BeautifulSoup) -> list[str]:
    found: list[str] = []
    for tag in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.IGNORECASE)})[:10]:
        raw = (tag.string or tag.get_text() or "").strip()
        if not raw or len(raw) > 200_000:
            continue
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                t = item.get("@type")
                if isinstance(t, str) and t not in found:
                    found.append(t)
                elif isinstance(t, list):
                    for sub in t:
                        if isinstance(sub, str) and sub not in found:
                            found.append(sub)
                graph = item.get("@graph")
                if isinstance(graph, list):
                    stack.extend(graph)
    return found[:12]


def extract_from_html(html_text: str, final_url: str, max_chars: int = DEFAULT_MAX_CHARS) -> dict:
    """Convert raw HTML into clean LLM-ready Markdown, headings, links, and metadata."""
    max_chars = max(500, min(int(max_chars or DEFAULT_MAX_CHARS), MAX_CHARS_LIMIT))
    soup = BeautifulSoup(html_text[:MAX_HTML_BYTES], "lxml")

    title = ""
    if soup.title and soup.title.string:
        title = re.sub(r"\s+", " ", soup.title.string).strip()[:240]
    meta_desc = ""
    md_tag = soup.find("meta", attrs={"name": re.compile(r"^description$", re.IGNORECASE)})
    if md_tag and md_tag.get("content"):
        meta_desc = re.sub(r"\s+", " ", str(md_tag["content"])).strip()[:400]

    headings = []
    for h in soup.find_all(["h1", "h2", "h3"])[:30]:
        txt = re.sub(r"\s+", " ", h.get_text(" ", strip=True)).strip()
        if txt:
            headings.append({"level": h.name, "text": txt[:160]})

    links: list[dict[str, str]] = []
    seen_href: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        abs_url = urljoin(final_url, href)
        if not abs_url.startswith(("http://", "https://")) or abs_url in seen_href:
            continue
        seen_href.add(abs_url)
        label = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()[:100]
        if label:
            links.append({"text": label, "url": abs_url})
        if len(links) >= 25:
            break

    jsonld_types = _extract_jsonld_types(soup)

    bare = trafilatura.bare_extraction(
        html_text[:MAX_HTML_BYTES],
        url=final_url,
        include_links=True,
        include_tables=True,
        favor_precision=False,
    )
    markdown = ""
    author = None
    published = None
    language = None
    if bare:
        bare_dict = bare.as_dict() if hasattr(bare, "as_dict") else dict(bare)
        markdown = (bare_dict.get("text") or "").strip()
        title = title or (bare_dict.get("title") or "")
        meta_desc = meta_desc or (bare_dict.get("description") or "")
        author = bare_dict.get("author")
        published = bare_dict.get("date")
        language = bare_dict.get("language")

    # Prefer trafilatura markdown output when available
    md_rendered = trafilatura.extract(
        html_text[:MAX_HTML_BYTES],
        url=final_url,
        output_format="markdown",
        include_links=True,
        include_tables=True,
    )
    if md_rendered and len(md_rendered.strip()) >= max(40, int(len(markdown) * 0.5)):
        markdown = md_rendered.strip()

    if not markdown:
        for junk in soup(["script", "style", "noscript", "svg"]):
            junk.decompose()
        body_text = re.sub(r"\n{3,}", "\n\n", soup.get_text("\n", strip=True))
        markdown = body_text.strip()

    truncated = len(markdown) > max_chars
    if truncated:
        markdown = markdown[:max_chars].rstrip() + "\n\n[...truncated]"

    words = len(markdown.split())
    return {
        "ok": True,
        "finalUrl": final_url,
        "title": title,
        "description": meta_desc,
        "author": author,
        "publishedDate": published,
        "language": language,
        "wordCount": words,
        "estimatedTokens": max(1, round(words * 1.33)),
        "truncated": truncated,
        "headings": headings,
        "jsonLdTypes": jsonld_types,
        "links": links,
        "markdown": markdown,
    }


async def extract_url_to_markdown(raw_url: str, max_chars: int = DEFAULT_MAX_CHARS, timeout: float = 12.0) -> dict:
    """Fetch a public URL safely (with redirect-SSRF protection) and extract LLM-ready Markdown."""
    ok, clean_or_err = validate_public_url(raw_url, resolve_dns=True)
    if not ok:
        return {"ok": False, "url": raw_url, "error": clean_or_err}

    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            max_redirects=5,
            timeout=timeout,
            headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,text/plain,text/markdown;q=0.9,*/*;q=0.5"},
            event_hooks={"request": [_ssrf_hook]},
        ) as client:
            async with client.stream("GET", clean_or_err) as resp:
                status = resp.status_code
                ctype = (resp.headers.get("content-type") or "").lower()
                final_url = str(resp.url)
                if status >= 400:
                    return {"ok": False, "url": clean_or_err, "finalUrl": final_url, "statusCode": status, "error": f"http_{status}"}
                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    chunks.append(chunk)
                    total += len(chunk)
                    if total >= MAX_HTML_BYTES:
                        break
                raw_bytes = b"".join(chunks)[:MAX_HTML_BYTES]
                text = raw_bytes.decode(resp.encoding or "utf-8", errors="replace")
    except httpx.ConnectError as ex:
        return {"ok": False, "url": clean_or_err, "error": str(ex)[:140]}
    except Exception as ex:
        return {"ok": False, "url": clean_or_err, "error": f"fetch_error:{type(ex).__name__}"}

    if "text/plain" in ctype or "text/markdown" in ctype or final_url.endswith((".md", ".txt")):
        max_c = max(500, min(int(max_chars or DEFAULT_MAX_CHARS), MAX_CHARS_LIMIT))
        body = text.lstrip("\ufeff").strip()
        truncated = len(body) > max_c
        if truncated:
            body = body[:max_c].rstrip() + "\n\n[...truncated]"
        words = len(body.split())
        return {
            "ok": True,
            "url": clean_or_err,
            "finalUrl": final_url,
            "statusCode": status,
            "title": final_url.rsplit("/", 1)[-1] or final_url,
            "description": "",
            "author": None,
            "publishedDate": None,
            "language": None,
            "wordCount": words,
            "estimatedTokens": max(1, int(round(words * 1.33))),
            "truncated": truncated,
            "headings": [],
            "jsonLdTypes": [],
            "links": [],
            "markdown": body,
        }

    result = extract_from_html(text, final_url, max_chars=max_chars)
    result["url"] = clean_or_err
    result["statusCode"] = status
    return result
