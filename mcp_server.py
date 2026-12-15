"""Zero-SDK stdio MCP Server that audits and generates ready-to-publish /llms.txt for any public site.

Implements Model Context Protocol JSON-RPC 2.0 over stdin/stdout so Claude Desktop,
Cursor, Windsurf, Cline, and autonomous agents can audit existing /llms.txt quality and
generate clean llmstxt.org-compliant files without headless browsers or paid API keys.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for cand in (ROOT, ROOT.parent.parent / "services" / "funnel"):
    if (cand == ROOT or (cand / "extractor.py").exists()) and str(cand) not in sys.path:
        sys.path.insert(0, str(cand))

import generator  # noqa: E402

SERVER_INFO = {"name": "llms-txt-generator-mcp", "version": "1.0.0"}
PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {
        "name": "generate_llms_txt",
        "description": (
            "Generate a ready-to-publish /llms.txt (llmstxt.org format) for any public website by reading its "
            "sitemap/robots.txt (or homepage links), fetching page titles & descriptions and grouping them into sections. "
            "SSRF-safe, HTTP-only, no API keys."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "domain": {"type": "string", "description": "Domain or URL, e.g. stripe.com"},
                "maxPages": {"type": "integer", "default": 25, "minimum": 3, "maximum": 60},
            },
            "required": ["domain"],
        },
    },
    {
        "name": "audit_and_fix_llms_txt",
        "description": (
            "Audit a website's existing /llms.txt for quality issues (missing file, UTF-8 BOM, plugin bloat, "
            "missing descriptions) and automatically generate a clean replacement /llms.txt with before/after score."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "domain": {"type": "string", "description": "Domain or URL to audit and fix, e.g. stripe.com"},
                "maxPages": {"type": "integer", "default": 25, "minimum": 3, "maximum": 60},
                "force": {"type": "boolean", "default": False, "description": "Regenerate even if current /llms.txt scores >= 75"},
            },
            "required": ["domain"],
        },
    },
]


async def handle_request(msg: dict) -> dict | None:
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "notifications/initialized":
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name == "generate_llms_txt":
                domain = str(args.get("domain", "")).strip()
                if not domain:
                    raise ValueError("Missing required argument: domain")
                payload = await generator.generate_llms_txt(domain, max_pages=int(args.get("maxPages", 25)))
            elif name == "audit_and_fix_llms_txt":
                domain = str(args.get("domain", "")).strip()
                if not domain:
                    raise ValueError("Missing required argument: domain")
                payload = await generator.audit_and_fix_llms_txt(
                    domain,
                    max_pages=int(args.get("maxPages", 25)),
                    force=bool(args.get("force", False)),
                )
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {name}"},
                }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
                    "isError": not bool(payload.get("ok", True)),
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                },
            }

    if req_id is None:
        return None
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


async def serve_stdio() -> None:
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    protocol = asyncio.StreamReaderProtocol(reader)
    await loop.connect_read_pipe(lambda: protocol, sys.stdin)

    while True:
        raw = await reader.readline()
        if not raw:
            break
        line = raw.decode("utf-8", "ignore").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            resp = await handle_request(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    asyncio.run(serve_stdio())
