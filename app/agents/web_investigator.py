from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
import httpx
from playwright.async_api import BrowserContext, Error as PlaywrightError, TimeoutError, async_playwright
from pydantic import BaseModel, Field
from readability import Document

from app.core.config import PLAYWRIGHT_NAV_TIMEOUT_MS, WEB_USER_AGENT
from app.schemas import CrawledPage, WebAgentResult
from app.services.structured_llm import StructuredLLMClient


PAGE_CANDIDATES: dict[str, list[str]] = {
    "home": [""],
    "about": ["about", "about-us", "company"],
    "contact": ["contact", "contact-us", "support"],
    "privacy": ["privacy", "privacy-policy"],
    "refund": ["refund", "refund-policy", "cancellation-and-refund"],
    "terms": ["terms", "terms-and-conditions"],
}

CONTACT_PATTERNS = [
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"(?:\+91[\s-]?)?[6-9]\d{9}\b"),
]


class WebsiteSummary(BaseModel):
    business_summary: str = Field(min_length=20, max_length=500)
    detected_business_name: str | None = None


@dataclass
class PageFetchResult:
    slug: str
    url: str
    status_code: int | None
    exists: bool
    html: str | None
    extracted_text: str | None
    page_title: str | None = None
    error: str | None = None


class WebInvestigatorAgent:
    agent_name = "web_investigator"

    def __init__(self) -> None:
        self.llm_client = StructuredLLMClient()

    async def run(self, website_url: str) -> WebAgentResult:
        base_url = self._normalize_base_url(website_url)
        warnings: list[str] = []
        page_results = await self._crawl_site(base_url)

        crawled_pages = [
            CrawledPage(
                url=result.url,
                slug=result.slug,
                status_code=result.status_code,
                exists=result.exists,
                extracted_text=result.extracted_text,
            )
            for result in page_results
        ]
        pages_found = [result.slug for result in page_results if result.exists]
        pages_missing = [slug for slug in PAGE_CANDIDATES if slug not in pages_found]

        for result in page_results:
            if result.error:
                warnings.append(f"{result.slug}: {result.error}")

        combined_text = self._build_combined_text(page_results)
        summary = self._summarize_site(base_url=base_url, combined_text=combined_text)
        detected_business_name = summary.detected_business_name or self._detect_business_name(page_results)
        contact_info_present = self._has_contact_info(page_results)
        confidence = self._compute_confidence(page_results=page_results, combined_text=combined_text)

        if not self.llm_client.enabled:
            warnings.append("Structured LLM summary unavailable; used heuristic summarization.")

        return WebAgentResult(
            agent_name=self.agent_name,
            confidence=confidence,
            raw_evidence=self._build_evidence(page_results),
            warnings=warnings,
            homepage_url=base_url,
            pages_found=pages_found,
            pages_missing=pages_missing,
            crawled_pages=crawled_pages,
            business_summary=summary.business_summary,
            contact_info_present=contact_info_present,
            detected_business_name=detected_business_name,
        )

    async def _crawl_site(self, base_url: str) -> list[PageFetchResult]:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=PLAYWRIGHT_NAV_TIMEOUT_MS / 1000,
            headers={"User-Agent": WEB_USER_AGENT},
        ) as http_client:
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(headless=True)
                context = await browser.new_context(user_agent=WEB_USER_AGENT)
                try:
                    tasks = [
                        self._fetch_best_candidate(
                            context=context,
                            http_client=http_client,
                            base_url=base_url,
                            slug=slug,
                            paths=paths,
                        )
                        for slug, paths in PAGE_CANDIDATES.items()
                    ]
                    return await asyncio.gather(*tasks)
                finally:
                    await context.close()
                    await browser.close()

    async def _fetch_best_candidate(
        self,
        *,
        context: BrowserContext,
        http_client: httpx.AsyncClient,
        base_url: str,
        slug: str,
        paths: list[str],
    ) -> PageFetchResult:
        for path in paths:
            candidate_url = base_url if path == "" else urljoin(base_url, path.lstrip("/"))
            result = await self._fetch_page(
                context=context,
                http_client=http_client,
                slug=slug,
                url=candidate_url,
            )
            if result.exists:
                return result
        return PageFetchResult(
            slug=slug,
            url=urljoin(base_url, paths[0] if paths else "/"),
            status_code=None,
            exists=False,
            html=None,
            extracted_text=None,
            error="All candidate paths missing or unreachable.",
        )

    async def _fetch_page(
        self,
        *,
        context: BrowserContext,
        http_client: httpx.AsyncClient,
        slug: str,
        url: str,
    ) -> PageFetchResult:
        page = await context.new_page()
        try:
            preflight = await http_client.get(url)
            status_code = preflight.status_code
            if status_code >= 400:
                return PageFetchResult(
                    slug=slug,
                    url=str(preflight.url),
                    status_code=status_code,
                    exists=False,
                    html=None,
                    extracted_text=None,
                    error=f"HTTP {status_code}",
                )

            response = await page.goto(url, wait_until="domcontentloaded", timeout=PLAYWRIGHT_NAV_TIMEOUT_MS)
            status_code = response.status if response else status_code
            html = await page.content()
            extracted_text = self._extract_main_text(html)
            page_title = self._extract_page_title(html)
            return PageFetchResult(
                slug=slug,
                url=str(preflight.url),
                status_code=status_code,
                exists=True,
                html=html,
                extracted_text=extracted_text,
                page_title=page_title,
            )
        except httpx.HTTPError as exc:
            return PageFetchResult(
                slug=slug,
                url=url,
                status_code=None,
                exists=False,
                html=None,
                extracted_text=None,
                error=str(exc),
            )
        except TimeoutError:
            return PageFetchResult(
                slug=slug,
                url=url,
                status_code=None,
                exists=False,
                html=None,
                extracted_text=None,
                error="Timed out while loading page.",
            )
        except PlaywrightError as exc:
            return PageFetchResult(
                slug=slug,
                url=url,
                status_code=None,
                exists=False,
                html=None,
                extracted_text=None,
                error=str(exc),
            )
        finally:
            await page.close()

    def _extract_main_text(self, html: str) -> str:
        article_html = Document(html).summary()
        soup = BeautifulSoup(article_html, "html.parser")
        text = soup.get_text(separator=" ", strip=True)
        return re.sub(r"\s+", " ", text).strip()

    def _extract_page_title(self, html: str) -> str | None:
        soup = BeautifulSoup(html, "html.parser")
        candidate = soup.find("h1") or soup.find("title")
        if not candidate:
            return None
        return re.sub(r"\s+", " ", candidate.get_text(" ", strip=True)).strip()

    def _build_combined_text(self, page_results: list[PageFetchResult]) -> str:
        chunks = []
        for result in page_results:
            if result.exists and result.extracted_text:
                chunks.append(f"[{result.slug}] {result.extracted_text}")
        return "\n".join(chunks)

    def _summarize_site(self, *, base_url: str, combined_text: str) -> WebsiteSummary:
        if self.llm_client.enabled and combined_text:
            llm_response = self.llm_client.generate_json(
                system_prompt=(
                    "You summarize merchant websites for payments onboarding. "
                    "Be factual, concise, and grounded only in the provided site text."
                ),
                user_prompt=(
                    f"Website: {base_url}\n"
                    "Summarize in 2-3 sentences what the business claims to do, and infer the business name if clear.\n"
                    f"Content:\n{combined_text[:6000]}"
                ),
                response_model=WebsiteSummary,
            )
            if isinstance(llm_response, WebsiteSummary):
                return llm_response

        return WebsiteSummary(
            business_summary=self._heuristic_summary(base_url=base_url, combined_text=combined_text),
            detected_business_name=None,
        )

    def _heuristic_summary(self, *, base_url: str, combined_text: str) -> str:
        if not combined_text:
            hostname = urlparse(base_url).netloc or base_url
            return f"Website {hostname} could not be meaningfully crawled, so business claims remain unverified."

        sentences = re.split(r"(?<=[.!?])\s+", combined_text)
        usable = [sentence.strip() for sentence in sentences if len(sentence.strip()) > 40]
        summary = " ".join(usable[:3])[:450].strip()
        return summary or f"Website content was sparse; unable to confidently summarize {base_url}."

    def _has_contact_info(self, page_results: list[PageFetchResult]) -> bool:
        extracted_text = " ".join(result.extracted_text or "" for result in page_results if result.exists)
        return any(pattern.search(extracted_text) for pattern in CONTACT_PATTERNS)

    def _compute_confidence(self, *, page_results: list[PageFetchResult], combined_text: str) -> float:
        reachable_pages = sum(1 for result in page_results if result.exists)
        structural_score = min(reachable_pages / len(PAGE_CANDIDATES), 1.0)
        content_score = 1.0 if len(combined_text) >= 400 else max(len(combined_text) / 400, 0.0)
        return round((structural_score * 0.6) + (content_score * 0.4), 2)

    def _build_evidence(self, page_results: list[PageFetchResult]) -> list[str]:
        evidence: list[str] = []
        for result in page_results:
            if result.extracted_text:
                evidence.append(f"{result.slug}: {result.extracted_text[:280]}")
            elif result.error:
                evidence.append(f"{result.slug}: {result.error}")
        return evidence[:8]

    def _detect_business_name(self, page_results: list[PageFetchResult]) -> str | None:
        for result in page_results:
            if result.slug == "home" and result.page_title:
                return result.page_title
        return None

    def _normalize_base_url(self, website_url: str) -> str:
        parsed = urlparse(website_url)
        if not parsed.scheme:
            website_url = f"https://{website_url}"
            parsed = urlparse(website_url)
        normalized = parsed._replace(path="/" if parsed.path in {"", None} else parsed.path, params="", query="", fragment="")
        return normalized.geturl()
