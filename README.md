# llms.txt Generator MCP Server

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![MCP Server](https://img.shields.io/badge/MCP-stdio%20%7C%20OCI-purple.svg)](#install)

Generate a ready-to-publish **`/llms.txt`** ([llmstxt.org](https://llmstxt.org) format) for any public website. The tool reads `robots.txt` → `sitemap.xml` (falls back to homepage links), fetches each page's title and meta description, groups pages into sections and returns the finished file.

HTTP-only (no headless browser), redirect-SSRF protected, no API keys. MIT licensed.

## Tools
- `generate_llms_txt(domain, maxPages=25)` → `{ok, origin, source, pagesIncluded, llmsTxt}`
- `audit_and_fix_llms_txt(domain, maxPages=25, force=false)` → audits existing `/llms.txt` (BOM, Yoast/RankMath autogen, missing descriptions) and automatically generates a clean replacement with `before` / `after` quality scores and `scoreDelta`

## Install
Docker / OCI:
```json
{"mcpServers": {"llms-txt-generator": {"command": "docker", "args": ["run", "-i", "--rm", "ghcr.io/bgdnkor/llms-txt-generator-mcp:1.0.0"]}}}
```
Local Python: `pip install -r requirements.txt`, then run `python3 mcp_server.py` as a stdio server.

## Companions
- [AI Readiness & llms.txt Auditor](https://github.com/bgdnkor/ai-readiness-seo-auditor) — audit the file you just generated
- [URL to Markdown MCP](https://github.com/bgdnkor/url-to-markdown-mcp)
- [B2B Contact Enricher](https://github.com/bgdnkor/b2b-contact-enricher)
- Hosted pay-per-call x402 v2 API (Base USDC, no signup): https://bgdnkor.github.io/ai-readiness-seo-auditor/

## License
MIT
