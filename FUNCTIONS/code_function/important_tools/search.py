import asyncio
from functools import lru_cache
from typing import Literal, Optional

from langchain_core.tools import tool
from tavily import (
    AsyncTavilyClient,
    BadRequestError,
    InvalidAPIKeyError,
    MissingAPIKeyError,
    UsageLimitExceededError,
)

MAX_RETRIES = 3
TIMEOUT = 30
MIN_SCORE = 0.4
MAX_CHARS = 2500
CACHE_SIZE = 100

_cache: dict[tuple, str] = {}


@lru_cache(maxsize=1)
def _get_client() -> AsyncTavilyClient:
    return AsyncTavilyClient()  # TAVILY_API_KEY env se


def _format(results: list[dict]) -> str:
    seen, unique = set(), []
    for r in sorted(results, key=lambda r: r.get("score", 0), reverse=True):
        url = r.get("url", "")
        if url not in seen:
            seen.add(url)
            unique.append(r)

    # low-score results hatao; sab low hon to top 2 rakho
    best = [r for r in unique if r.get("score", 0) >= MIN_SCORE] or unique[:2]

    return "\n\n".join(
        f"[{i}] {r.get('title', '')}\n"
        f"URL: {r.get('url', '')}\n"
        f"{r.get('content', '')[:MAX_CHARS]}"
        for i, r in enumerate(best, 1)
    )


@tool
async def tavily_search(
    query: str,
    domains: Optional[list[str]] = None,
    time_range: Optional[Literal["day", "week", "month", "year"]] = None,
    deep: bool = False,
) -> str:
    """Search the web for programming documentation, errors and code examples.

    Args:
        query: Specific query. Include library name, version and exact error message.
        domains: Limit to these sites, e.g. ["docs.langchain.com", "github.com"].
        time_range: Use only when recent results are needed.
        deep: True for hard bugs or when a basic search was not enough.
    """
    query = " ".join(query.split())[:400]
    if not query:
        return "Search query cannot be empty."

    key = (query.lower(), tuple(sorted(domains or [])), time_range, deep)
    if key in _cache:
        return _cache[key]

    params = {
        "query": query,
        "search_depth": "advanced" if deep else "basic",
        "chunks_per_source": 3,
        "max_results": 8 if deep else 5,
        "include_answer": False,
    }
    if domains:
        params["include_domains"] = domains
    if time_range:
        params["time_range"] = time_range

    for attempt in range(MAX_RETRIES):
        try:
            response = await asyncio.wait_for(
                _get_client().search(**params), timeout=TIMEOUT
            )
            break
        # in errors par retry ka faida nahi
        except (MissingAPIKeyError, InvalidAPIKeyError):
            return "Search failed: Tavily API key missing or invalid. Do not retry."
        except UsageLimitExceededError:
            return "Search failed: Tavily usage limit exceeded. Do not retry."
        except BadRequestError as e:
            return f"Search failed: bad request ({e}). Change the query or arguments."
        except Exception as e:
            if attempt == MAX_RETRIES - 1:
                return f"Search failed after {MAX_RETRIES} attempts: {type(e).__name__}"
            await asyncio.sleep(2**attempt)

    results = response.get("results", [])
    if not results:
        return "No results found. Try a broader query or remove filters."

    output = _format(results)
    if len(_cache) >= CACHE_SIZE:
        _cache.pop(next(iter(_cache)))
    _cache[key] = output
    return output