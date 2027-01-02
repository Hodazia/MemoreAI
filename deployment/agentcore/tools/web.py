from __future__ import annotations

import asyncio
import ipaddress
import logging
import time
from urllib.parse import urlparse

from langchain.tools import tool
from tavily import TavilyClient

from ..settings import get_settings

logger = logging.getLogger(__name__)


def _get_tavily_client() -> TavilyClient:
    settings = get_settings()
    if not settings.tavily_api_key:
        raise RuntimeError("Web research is not configured. Set TAVILY_API_KEY in the environment.")
    return TavilyClient(api_key=settings.tavily_api_key)


def _validate_public_url(url: str) -> str:
    """Reject non-HTTP schemes and obvious localhost/private IP targets."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Only HTTP and HTTPS urls are allowed")
    if not parsed.hostname:
        raise ValueError("A valid URL hostname is required. ")
    hostname = parsed.hostname.lower()
    if hostname in {"localhost", "localhost.localdomain"}:
        raise ValueError("LocalHost URL's are not allowed.")
    try:
        address = ipaddress.ip_address(hostname)
        if not address.is_global:
            raise ValueError("Private, loopback, and reserved IP addresses are not allowed.")
    except ValueError as exc:
        if "not allowed" in str(exc):
            raise
    return url.strip()


async def _run_sync(func, *args, **kwargs):
    return await asyncio.to_thread(func, *args, **kwargs)


def _format_search_results(response: dict) -> str:
    results = response.get("results", [])
    if not results:
        return "No relevant web results were found."
    lines = []
    for index, result in enumerate(results, start=1):
        lines.append(
            f"Result {index}\n"
            f"Title: {result.get('title', 'Untitled')}\n"
            f"URL: {result.get('url', '')}\n"
            f"Score: {result.get('score', 'unknown')}\n"
            f"Content: {(result.get('content') or '')[:2500]}"
        )
    return "\n\n".join(lines)


def build_web_tools():
    settings = get_settings()
    if not settings.tavily_api_key:
        return []

    client = _get_tavily_client()

    @tool
    async def search_web(query: str, topic: str = "general", search_depth: str = "advanced") -> str:
        """Search current public web information.

        Use for current events, recent AI developments, current
        software documentation, versions, product information,
        regulations, and facts that may have changed.

        topic must be general or news.
        search_depth must be basic or advanced.
        Include source URLs in the final response.
        """
        if topic not in {"general", "news"}:
            return "Invalid topic. Use general or news."
        if search_depth not in {"basic", "advanced"}:
            return "Invalid search depth. Use basic or advanced."

        response = await _run_sync(
            client.search,
            query=query,
            topic=topic,
            search_depth=search_depth,
            max_results=max(1, min(settings.tavily_max_results, 10)),
        )
        return _format_search_results(response)

    @tool
    async def extract_url(urls: list[str]) -> str:
        """Extract readable content from one or more specific URLs.

        Use after web search when the answer requires more detail
        than a search snippet. Supply HTTP/HTTPS URLs only.
        Provide no more than 5 URLs per call.
        """
        if not urls or len(urls) > 5:
            return "Provide between 1 and 5 URLs."
        try:
            validated_urls = [_validate_public_url(url) for url in urls]
        except ValueError as exc:
            return f"URL validation failed: {exc}"

        response = await _run_sync(client.extract, urls=validated_urls, extract_depth="basic")
        results = response.get("results", [])
        failed = response.get("failed_results", [])
        sections = []
        for result in results:
            sections.append(
                f"URL: {result.get('url', '')}\nContent:\n{(result.get('raw_content') or '')[:6000]}"
            )
        if failed:
            sections.append(
                "Some URLs could not be extracted:\n"
                + "\n".join(f"- {i.get('url')}: {i.get('error', 'Unknown error')}" for i in failed)
            )
        return "\n\n".join(sections) or "No page content could be extracted."

    @tool
    async def map_website(url: str, limit: int = 20) -> str:
        """Discover URLs inside a website.

        Use when the user wants to explore a documentation site,
        find relevant sections, or plan a knowledge-base ingestion.
        This returns URLs; it does not extract full page contents.
        """
        try:
            validated_url = _validate_public_url(url)
        except ValueError as exc:
            return f"URL validation failed: {exc}"

        response = await _run_sync(
            client.map,
            url=validated_url,
            max_depth=2,
            limit=max(1, min(limit, 50)),
        )
        urls = response.get("results", [])
        if not urls:
            return "No site URLs were discovered."
        return "Discovered website URLs:\n" + "\n".join(f"- {item}" for item in urls)

    @tool
    async def crawl_website(url: str, instructions: str, limit: int = 10) -> str:
        """Traverse a website and extract content from multiple pages.

        Use only for a focused website-ingestion or documentation
        exploration task. Tavily Crawl may require account approval.
        Limit the number of pages to avoid excessive results.
        """
        try:
            validated_url = _validate_public_url(url)
        except ValueError as exc:
            return f"URL validation failed: {exc}"

        try:
            response = await _run_sync(
                client.crawl,
                url=validated_url,
                max_depth=2,
                limit=max(1, min(limit, 20)),
                instructions=instructions[:1000],
            )
        except Exception:
            logger.exception("Tavily crawl failed")
            return (
                "Website crawling failed. Check whether Crawl is "
                "enabled for your Tavily account and inspect the application logs."
            )

        results = response.get("results", [])
        if not results:
            return "The crawl returned no pages."
        return "\n\n".join(
            f"URL: {item.get('url', '')}\nContent: {(item.get('raw_content') or '')[:3000]}"
            for item in results
        )

    @tool
    async def research_topic(topic: str) -> str:
        """Create an in-depth research report on a topic using Tavily Research.

        Use for broad research, technology comparisons, market
        research, and comprehensive reports that need multiple
        sources. This is slower than ordinary web search.
        """
        if len(topic.strip()) < 5:
            return "Please provide a more specific research topic."

        try:
            started = await _run_sync(
                client.research,
                input=topic[:4000],
                model=settings.tavily_research_model,
                citation_format="apa",
            )
            request_id = started.get("request_id")
            if not request_id:
                return "Tavily did not return a research request ID."

            deadline = time.monotonic() + 90
            result = None
            while time.monotonic() < deadline:
                result = await _run_sync(client.get_research, request_id)
                status = result.get("status", "").lower()
                if status in {"completed", "complete", "success"}:
                    break
                if status in {"failed", "error", "cancelled"}:
                    return f"The research task did not complete. Status: {status}"
                await asyncio.sleep(3)
            else:
                return (
                    "Research is taking longer than the interactive request window. "
                    f"Request ID: {request_id}. Please narrow the topic or try again."
                )

            content = result.get("content", "")
            sources = result.get("sources", [])
            source_lines = []
            for source in sources[:20]:
                if isinstance(source, dict):
                    source_lines.append(f"- {source.get('title', 'Source')}: {source.get('url', '')}")
                else:
                    source_lines.append(f"- {source}")

            return (
                f"Research report:\n{content[:12000]}\n\nSources:\n"
                + ("\n".join(source_lines) if source_lines else "No source list returned.")
            )
        except Exception:
            logger.exception("Tavily research failed")
            return "The research operation failed. Check logs and Tavily account configuration."

    return [search_web, extract_url, map_website, crawl_website, research_topic]
