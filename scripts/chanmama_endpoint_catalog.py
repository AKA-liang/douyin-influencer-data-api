"""Extract and optionally probe Chanmama author-detail endpoints.

Usage:
  python scripts/chanmama_endpoint_catalog.py
  python scripts/chanmama_endpoint_catalog.py --probe 45997544711
"""

from __future__ import annotations

import argparse
import asyncio
import re
from pathlib import Path
from typing import Any

import httpx

from web.chanmama.scraper import CHANMAMA_DOUYIN_HOME, ChanmamaScraper


def extract_endpoints() -> list[str]:
    endpoints: set[str] = set()
    for path in Path("data/debug").glob("*.decoded.js"):
        text = path.read_text(encoding="utf-8", errors="ignore")
        endpoints.update(re.findall(r"[\"']([^\"']*author/detail[^\"']*)[\"']", text))
    return sorted(ep for ep in endpoints if not ep.startswith("https://api-mock"))


async def probe(query: str) -> None:
    scraper = ChanmamaScraper()
    candidates = await scraper.search_candidates(query)
    if not candidates:
        print("No candidates found")
        return

    author = candidates[0]
    author_id = str(author.get("author_id") or "")
    print(f"Probing author_id={author_id} nickname={author.get('nickname')}")

    sections, raw_data, window = await _collect(scraper, author_id, author)
    print("Request window:", window)
    for section, meta in sections.get("_status", {}).items():
        print(section, meta)

    for key, result in raw_data["endpoints"].items():
        data = result.get("data")
        print(
            "OK" if result.get("ok") else "ERR",
            key,
            result.get("path"),
            _shape(data),
            result.get("error") or "",
        )


async def _collect(
    scraper: ChanmamaScraper, author_id: str, author: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any], dict[str, str | int]]:
    token = await scraper._get_api_token()
    headers = scraper._api_headers(token=token, referer=CHANMAMA_DOUYIN_HOME)
    async with httpx.AsyncClient(timeout=30.0, headers=headers, follow_redirects=True) as client:
        detail = await scraper._api_author_detail(client, author_id)
        sections, raw_data, window = await scraper._collect_detail_sections(
            client, author_id, author, detail
        )
    sections["_status"] = scraper._build_section_status(raw_data["endpoints"])
    return sections, raw_data, window


def _shape(value: Any) -> str:
    if isinstance(value, dict):
        return "dict:" + ",".join(list(value.keys())[:8])
    if isinstance(value, list):
        return f"list[{len(value)}]"
    return type(value).__name__


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", help="Douyin ID or nickname to probe with live Chanmama API")
    args = parser.parse_args()

    print("Static author/detail endpoints:")
    for endpoint in extract_endpoints():
        print(endpoint)

    if args.probe:
        asyncio.run(probe(args.probe))


if __name__ == "__main__":
    main()
