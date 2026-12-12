import asyncio
import ipaddress
from urllib.parse import urlparse
from playwright.async_api import async_playwright
from bs4 import BeautifulSoup
from langchain_core.tools import tool
from tavily import AsyncTavilyClient

from layers.config import get_settings


settings = get_settings()
tavily = AsyncTavilyClient(api_key=settings.tavily_api_key)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/138.0.0.0 Safari/537.36"
    )
}

DOMAINS = [
    "nepra.org.pk", "ogra.org.pk", "ppib.gov.pk", "sbp.org.pk", "pbs.gov.pk",
    "finance.gov.pk", "pc.gov.pk", "secp.gov.pk", "hec.gov.pk", "pmd.gov.pk",
    "ndma.gov.pk", "na.gov.pk", "pide.org.pk", "sdpi.org", "dawn.com",
    "brecorder.com", "tribune.com.pk", "thenews.com.pk", "arabnews.pk",
    "arxiv.org", "nature.com", "science.org", "pnas.org", "sciencedirect.com",
    "springer.com", "ieee.org", "acm.org", "jstor.org", "ssrn.com", "nber.org",
    "semanticscholar.org", "plos.org", "ncbi.nlm.nih.gov", "pubmed.ncbi.nlm.nih.gov",
    "nih.gov", "cdc.gov", "who.int", "apa.org", "nhs.uk", "mayoclinic.org",
    "worldbank.org", "imf.org", "oecd.org", "adb.org", "ilo.org", "un.org",
    "unicef.org", "unesco.org", "ourworldindata.org", "iea.org", "irena.org",
    "ember-energy.org", "ieefa.org", "wri.org", "ipcc.ch",
    "research.google", "deepmind.google", "anthropic.com", "huggingface.co",
    "pytorch.org", "tensorflow.org", "docs.python.org", "learn.microsoft.com",
    "cloud.google.com", "martinfowler.com",'gov'  "ieefa.org", "edu",
    "reuters.com", "apnews.com", "bbc.com", "ft.com", "economist.com",
]



HARMFUL_AND_NOISE_DOMAINS = [
    "celebritiesdeaths.com", "bestbudgetusa.com", "harmonyhustle.com",
    "historyfact.in", "countylocalnews.com", "tnewsnetwork.com",
    "wavefunction.info", "scoopearth.com", "filthylucre.com",
    "famadillo.com", "getintoknowledge.com", "viralstrange.com",
    "thefactsite.com", "facts.net", "knowledgenuts.com",
    "dailyoccupation.com", "trendingsnews.com", "newsbreak.com",

    "bleepcoder.com", "code-examples.net", "githubja.io",
    "githubja.com", "programtalk.com", "gitmemory.com",
    "coder.work", "copyprogramming.com", "exchangetuts.com",

    "quora.com", "reddit.com", "pinterest.com",
    "instagram.com", "tiktok.com", "linkedin.com",
    "facebook.com", "x.com", "twitter.com",
    "youtube.com", "threads.net", "tumblr.com",

    "medium.com", "substack.com", "blogspot.com",
    "wordpress.com", "wixsite.com", "weebly.com",
    "livejournal.com", "hubpages.com", "vocal.media",

    "answers.com", "ehow.com", "wikihow.com",
    "buzzfeed.com", "dailymail.co.uk", "thetab.com",
    "ranker.com", "thoughtcatalog.com", "listverse.com",

    "slideshare.net", "scribd.com", "coursehero.com",
    "chegg.com", "studocu.com", "docsity.com",
    "academia.edu", "researchgate.net",

    "lovable.app", "replit.com", "glitch.me",
    "pastebin.com", "codepen.io", "jsfiddle.net",

    "pakalumni.com", "wikipedia.org",
    "worldnewsdailyreport.com", "beforeitsnews.com",
    "yournews.com", "naturalnews.com",
    "thepeoplesvoice.tv", "newspunch.com"
]


async def search_raw(query: str, max_results: int = 5) -> list[dict]:
    """Search recent, date-verified web results."""
    result = await tavily.search(
    query=query,
    topic="general",
    max_results=max_results,
    search_depth="advanced",
    include_published_date=True,
    exclude_domains=HARMFUL_AND_NOISE_DOMAINS,
    include_domains=DOMAINS,
    include_domains_mode="prefer",

)

    return [
        {
            "url": item["url"],
            "title": item.get("title", ""),
            "snippet": (item.get("content") or "")[:800],
            "published_date": item.get("published_date"),
        }
        for item in result.get("results", [])
    ]


async def is_safe_url(url: str) -> bool:
    """Allow only public HTTP/HTTPS URLs; block local/private addresses."""
    try:
        parsed = urlparse(url)

        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            return False

        loop = asyncio.get_running_loop()
        addresses = await loop.getaddrinfo(
            parsed.hostname,
            None,
            type=0,
            proto=0,
        )

        for _, _, _, _, sockaddr in addresses:
            ip = ipaddress.ip_address(sockaddr[0])

            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_reserved
                or ip.is_multicast
                or ip.is_unspecified
            ):
                return False

        return True

    except Exception:
        return False


def extract_readable_text(html: str, max_chars: int) -> str:
    """CPU-HTML parsing, kept outside the async network operation."""
    soup = BeautifulSoup(html, "html.parser")

    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()

    return soup.get_text(separator="\n", strip=True)[:max_chars]


OBSCURA_WS = "ws://127.0.0.1:9222"


async def fetch_page(url: str, max_chars: int = 10000) -> str:
    """Fetch and extract readable text from a public webpage using Obscura."""
    if not await is_safe_url(url):
        return "Error: URL is not allowed"

    try:
        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp(OBSCURA_WS)
            try:
                page = await browser.new_page()
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)

                # redirect ke baad final URL bhi safe hona chahiye
                if not await is_safe_url(page.url):
                    return "Error: redirected to a URL that is not allowed"

                html = await page.content()
            finally:
                await browser.close()

        return await asyncio.to_thread(extract_readable_text, html, max_chars)

    except Exception as exc:
        return f"Error: {exc}"


@tool
async def get_search(query: str) -> str:
    """Search the web for recent, reliable, date-verified information."""
    try:
        results = await search_raw(query)
    except Exception as exc:
        return f"Search error: {exc}"

    if not results:
        return "No recent date-verified results found."

    return "\n\n".join(
        (
            f"URL: {item['url']}\n"
            f"Title: {item['title']}\n"
            f"Published: {item['published_date'] or 'Unknown'}\n"
            f"Snippet: {item['snippet']}"
        )
        for item in results
    )


@tool
async def get_information(url: str) -> str:
    """Extract readable text content from a safe public webpage URL."""
    return await fetch_page(url)