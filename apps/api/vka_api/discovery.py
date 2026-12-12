"""User-confirmed discovery. No source reads, tools, retries or model calls."""

import asyncio
import hashlib
import json
import re
import unicodedata

import httpx
from fastapi import Request
from starlette.responses import JSONResponse
from vka_core.source_fetch import FetchError, _canonical

from vka_api.import_routes import _parse_json
from vka_api.local_http import problem


async def tavily(query, key):
    async with httpx.AsyncClient(trust_env=False, timeout=8, follow_redirects=False) as client:
        async with client.stream(
            "POST",
            "https://api.tavily.com/search",
            headers={"Authorization": f"Bearer {key}", "Accept-Encoding": "identity"},
            json={
                "query": query,
                "search_depth": "basic",
                "auto_parameters": False,
                "max_results": 10,
                "include_answer": False,
                "include_raw_content": False,
            },
        ) as response:
            if (
                response.status_code != 200
                or response.headers.get("content-encoding", "identity") != "identity"
            ):
                raise ValueError
            raw = bytearray()
            async for chunk in response.aiter_raw():
                if len(raw) + len(chunk) > 512_000:
                    raise ValueError
                raw.extend(chunk)
            results = json.loads(raw)["results"]
            if not isinstance(results, list) or len(results) > 10:
                raise ValueError
            return results


def clean_results(rows):
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            url, host, _ = _canonical(row.get("url"))
        except (FetchError, UnicodeError):
            continue
        if "." not in host or host.endswith((".internal", ".local")):
            continue
        if not all(isinstance(row.get(k), str) for k in ("title", "content")):
            continue
        if any(unicodedata.category(c) in {"Cs", "Cf"} for c in row["title"] + row["content"]):
            continue
        yield {
            **{
                k: row[k]
                for k in ("sponsored", "ad", "is_ad", "is_sponsored", "promoted", "advertisement")
                if k in row and type(row[k]) in (str, bool, int)
            },
            "url": url,
            "title": " ".join(row["title"].split())[:240],
            "content": " ".join(row["content"].split())[:2000],
        }


def valid(data):
    if not isinstance(data, dict) or set(data) != {
        "topic",
        "query",
        "language",
        "intent",
        "scope",
        "consent",
    }:
        return False
    if (
        data["consent"] is not True
        or data["intent"] not in ("facts", "experience", "general")
        or data["language"] not in ("zh", "en", "auto")
    ):
        return False
    for field, limit in (("topic", 80), ("query", 120)):
        value = data[field]
        if not isinstance(value, str) or not 1 <= len(value) <= limit or value.strip() != value:
            return False
        if any(unicodedata.category(c).startswith("C") for c in value):
            return False
    if not isinstance(data.get("scope"), str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", data["scope"]
    ):
        return False
    q = data["query"]
    return data["topic"] in q and not re.search(
        r"@|://|(?:sk|tvly)-|\d{7,}|(?:token|密码|密钥|api[_ -]?key)\s*[:=：]", q, re.I
    )


def install(app, key, limit):
    remaining = limit
    cache = {}
    lock = asyncio.Lock()

    async def discover(request: Request):
        nonlocal remaining
        if request.scope.get("query_string"):
            return problem(400, "invalid_query")
        raw = await request.body()
        if len(raw) > 2048:
            return problem(413, "body_too_large")
        try:
            data = _parse_json(raw)
        except (ValueError, RecursionError):
            return problem(400, "invalid_json")
        if not valid(data):
            return problem(422, "invalid_query")
        if not key or lock.locked():
            return problem(503, "discovery_unavailable")
        from vka_core.discovery_rank import rank

        async with lock:
            query = data["query"]
            fingerprint = hashlib.sha256((data["scope"] + "\0" + query).encode()).digest()
            if fingerprint not in cache:
                if remaining <= 0:
                    return problem(429, "discovery_limit")
                remaining -= 1
                try:
                    async with asyncio.timeout(12):
                        cache[fingerprint] = list(clean_results(await tavily(query, key)))
                        asyncio.get_running_loop().call_later(900, cache.pop, fingerprint, None)
                except Exception:
                    return problem(503, "discovery_unavailable")
            rows = rank(data["topic"], data["intent"], data["language"], cache[fingerprint])
            for row in rows:
                row["source_id"] = "web-" + hashlib.sha256(row["url"].encode()).hexdigest()[:16]
            return JSONResponse(
                {"provider": "tavily", "candidates": rows}, headers={"Cache-Control": "no-store"}
            )

    app.add_api_route("/v1/discovery/search", discover, methods=["POST"])
