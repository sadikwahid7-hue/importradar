"""Téléchargement des pages : direct (httpx) avec repli optionnel sur l'API Firecrawl si le site bloque."""
from __future__ import annotations

import json
import logging
import os
import random
import re
import time

import httpx

log = logging.getLogger("fetch")

UAS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
]
NEXT_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)

_client: httpx.Client | None = None


def client() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(timeout=30, follow_redirects=True, http2=False)
    return _client


def _direct(url: str, marker: str = "__NEXT_DATA__") -> str | None:
    headers = {"User-Agent": random.choice(UAS), "Accept-Language": "de-DE,de;q=0.9,fr;q=0.8",
               "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
    try:
        r = client().get(url, headers=headers)
        if r.status_code == 200 and marker in r.text:
            return r.text
        log.warning("direct %s -> HTTP %s", url, r.status_code)
    except httpx.HTTPError as e:
        log.warning("direct %s -> %s", url, e)
    return None


def _firecrawl(url: str) -> str | None:
    key = os.getenv("FIRECRAWL_API_KEY")
    if not key:
        return None
    try:
        r = client().post("https://api.firecrawl.dev/v2/scrape", timeout=90,
                          headers={"Authorization": f"Bearer {key}"},
                          json={"url": url, "formats": ["rawHtml"], "onlyMainContent": False, "maxAge": 0})
        if r.status_code == 200:
            return (r.json().get("data") or {}).get("rawHtml")
        log.warning("firecrawl %s -> HTTP %s %s", url, r.status_code, r.text[:200])
    except httpx.HTTPError as e:
        log.warning("firecrawl %s -> %s", url, e)
    return None


def get_html(url: str, retries: int = 2, marker: str = "__NEXT_DATA__") -> str | None:
    for i in range(retries):
        html = _direct(url, marker)
        if html:
            return html
        time.sleep(2 + 3 * i)
    return _firecrawl(url)


def next_data(html: str) -> dict | None:
    m = NEXT_RE.search(html or "")
    return json.loads(m.group(1)) if m else None


def get_next_data(url: str) -> dict | None:
    html = get_html(url)
    return next_data(html) if html else None
