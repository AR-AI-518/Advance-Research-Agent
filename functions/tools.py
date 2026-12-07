import ipaddress
import socket
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from langchain_core.tools import tool
from tavily import TavilyClient

from layers.config import get_settings

settings = get_settings()
tavily = TavilyClient(api_key=settings.tavily_api_key)   

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/138.0.0.0 Safari/537.36"
    )
}


def search_raw(query: str, max_results: int = 5) -> list[dict]:
    """Search the web and return results as a list of dictionaries."""
    result = tavily.search(query=query, max_results=max_results)
    return [
        {
            "url": r["url"],
            "title": r.get("title", ""),
            "snippet": (r.get("content") or "")[:500],
        }
        for r in result.get("results", [])
    ]


def is_safe_url(url: str) -> bool:
    """Allow only public HTTP/HTTPS URLs and block private or local addresses to prevent SSRF."""
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        for info in socket.getaddrinfo(parsed.hostname, None):
            ip = ipaddress.ip_address(info[4][0])
            if (ip.is_private or ip.is_loopback or ip.is_link_local
                    or ip.is_reserved or ip.is_multicast):
                return False
        return True
    except Exception:
        return False


def fetch_page(url: str, max_chars: int = 3000) -> str:
    """Fetch and extract readable text from a webpage. Returns an error message if fetching fails."""
    if not is_safe_url(url):
        return "Error: URL is not allowed"
    try:
        response = requests.get(url, headers=HEADERS, timeout=10)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        text = soup.get_text(separator="\n", strip=True)
        return text[:max_chars]
    except Exception as e:
        return f"Error: {str(e)}"



@tool
def get_search(query: str) -> str:
    '''Search the web for recent and reliable topic'''
    try:
        results = search_raw(query)
    except Exception as e:
        return f"Error: {str(e)}"
    return "\n\n".join(
        f"URL: {r['url']}\nTitle: {r['title']}\nSnippet: {r['snippet']}"
        for r in results
    )


@tool
def get_information(url: str) -> str:
    """Extract the main text content from a webpage URL."""
    return fetch_page(url)