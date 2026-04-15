from __future__ import annotations

import logging
import re
from datetime import date, datetime
from typing import Any

from bs4 import BeautifulSoup, Tag
from playwright.sync_api import sync_playwright
from pydantic import ValidationError

from tools.crawlers.base_crawler import BaseCrawler
from tools.schemas import Criteria, Job

# "MM / DD" at start of card content (posting date)
DATE_PREFIX_RE = re.compile(r"^(\d{1,2})\s*/\s*(\d{1,2})\s*")
# Full-width pipe separates company name from industry
COMPANY_INDUSTRY_SEP_RE = re.compile(r"[｜|]")

logger = logging.getLogger(__name__)

BASE_URL = "https://www.1111.com.tw"
SEARCH_URL_TEMPLATE = "https://www.1111.com.tw/search/job?ks={keyword}&page={page}"


class Crawler1111(BaseCrawler):
    """1111 人力銀行 crawler (Playwright-based).

    1111 is a Nuxt.js app that server-rejects plain HTTP requests with
    SSL quirks and also requires JS to render job cards. We use Playwright
    (chromium headless) to fetch each page.
    """

    platform_name = "1111"

    def search(self, keyword: str, max_pages: int = 3) -> list[Job]:
        jobs: list[Job] = []
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                context = browser.new_context(
                    user_agent=self._pick_ua(),
                    viewport={"width": 1280, "height": 900},
                    locale="zh-TW",
                )
                page = context.new_page()
                for page_num in range(1, max_pages + 1):
                    self._throttle()
                    try:
                        page_jobs = self._fetch_page(page, keyword, page_num)
                    except Exception as e:
                        logger.warning("1111 page %d fetch failed: %s", page_num, e)
                        break
                    if not page_jobs:
                        logger.info("1111 page %d returned 0 jobs, stopping.", page_num)
                        break
                    jobs.extend(page_jobs)
            finally:
                browser.close()
        return jobs

    def _fetch_page(self, page, keyword: str, page_num: int) -> list[Job]:
        url = SEARCH_URL_TEMPLATE.format(
            keyword=keyword.replace(" ", "+"), page=page_num
        )
        logger.info("1111 fetching page %d: %s", page_num, url)
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        # Wait for job cards to appear (hydration takes a moment)
        try:
            page.wait_for_selector("div.job-card", timeout=10000)
        except Exception:
            logger.warning("1111 page %d: job cards did not appear in time", page_num)
            return []
        # Give a little extra time for all cards to render
        page.wait_for_timeout(1500)

        html = page.content()
        soup = BeautifulSoup(html, "html.parser")

        # Only take top-level job cards (filter out nested matches)
        all_cards = soup.find_all("div", class_="job-card")
        cards = [c for c in all_cards if not c.find_parent("div", class_="job-card")]
        logger.info("1111 page %d: %d cards", page_num, len(cards))

        jobs: list[Job] = []
        for card in cards:
            try:
                jobs.append(self._parse_card(card))
            except (ValidationError, ValueError, AttributeError) as e:
                logger.debug("skipping malformed 1111 card: %s", e)
        return jobs

    def _parse_card(self, card: Tag) -> Job:
        # Title link (first anchor whose href starts with /job/)
        title_a = card.find("a", href=lambda h: h and h.startswith("/job/"))
        if not title_a:
            raise ValueError("no /job/ title link")
        title = title_a.get_text(strip=True)
        href = title_a.get("href", "")
        url = href if href.startswith("http") else BASE_URL + href

        # job_id from href: /job/130226748 → "130226748"
        m = re.search(r"/job/(\d+)", href)
        if not m:
            raise ValueError(f"unparseable job href: {href}")
        job_id = f"1111-{m.group(1)}"

        # Company: first anchor pointing to /corp/ or /company-profile/, else fallback
        company_raw = ""  # full original string (may include industry after ｜)
        corp_a = card.find(
            "a",
            href=lambda h: h and ("/corp/" in h or "/company-profile/" in h or "/hunter/" in h),
        )
        if corp_a:
            company_raw = corp_a.get_text(strip=True)
        else:
            sibling = title_a.find_next(["h3", "h4", "p", "a"])
            if sibling:
                text = sibling.get_text(strip=True)
                if text and text != title:
                    company_raw = text

        # Split "台積電｜半導體製造" → company="台積電", industry="半導體製造"
        company = company_raw
        industry = ""
        if company_raw:
            parts = COMPANY_INDUSTRY_SEP_RE.split(company_raw, maxsplit=1)
            company = parts[0].strip()
            if len(parts) > 1:
                industry = parts[1].strip()

        # Condition row: location / salary / education / experience
        condition = card.find("div", class_="job-card-condition")
        location = salary_text = education = experience = ""
        if condition:
            items = condition.find_all("div", class_="job-card-condition__item")
            texts = [it.get_text(strip=True) for it in items]
            # Fixed order: location, salary, education, experience
            if len(texts) >= 1:
                location = texts[0]
            if len(texts) >= 2:
                salary_text = texts[1]
            if len(texts) >= 3:
                education = texts[2]
            if len(texts) >= 4:
                experience = texts[3]

        # Description: text inside the card's content area, excluding the
        # condition row. Simple approach: take all text minus the structured bits.
        content_el = card.find("div", class_="job-card__content") or card
        raw_text = content_el.get_text(strip=True, separator=" ")

        # Extract & strip leading "MM / DD" date (the card's posting date)
        posted = None
        date_match = DATE_PREFIX_RE.match(raw_text)
        if date_match:
            month, day = int(date_match.group(1)), int(date_match.group(2))
            try:
                # Assume current year; if month is in the future, it's last year
                today = date.today()
                year = today.year
                candidate = date(year, month, day)
                if candidate > today:
                    candidate = date(year - 1, month, day)
                posted = candidate
            except ValueError:
                posted = None
            raw_text = raw_text[date_match.end():]

        # Remove pieces we've already parsed. Strip the full company_raw
        # (which may include "｜ industry") before stripping smaller pieces.
        description = raw_text
        for chunk in (
            company_raw, title, company, industry, location,
            salary_text, education, experience,
        ):
            if chunk:
                description = description.replace(chunk, " ")
        # Clean up leftover separators and whitespace
        description = re.sub(r"[｜|]\s*", " ", description)
        description = re.sub(r"\s+", " ", description).strip()
        # Cap very long JD
        if len(description) > 1500:
            description = description[:1500] + "..."

        salary_min, salary_max = self._parse_salary(salary_text)

        return Job(
            id=job_id,
            platform="1111",
            title=title,
            company=company,
            salary_min=salary_min,
            salary_max=salary_max,
            location=location,
            experience=experience or None,
            education=education or None,
            skills=[],
            description=description or title,
            url=url,
            posted_date=posted,
        )

    @staticmethod
    def _parse_salary(text: str | None) -> tuple[int | None, int | None]:
        """Extract salary range from 1111's free-form strings.

        Examples seen:
          '面議（經常性薪資達4萬元或以上）'        → (40000, None)
          '月薪 42,000元 以上'                   → (42000, None)
          '月薪 38,000~50,000元'                  → (38000, 50000)
          '面議'                                  → (None, None)
          '年薪 100萬~140萬'                      → monthly equivalent
        """
        if not text:
            return None, None

        is_yearly = "年薪" in text
        # Special pattern: "經常性薪資達N萬" (often nested in 面議(...))
        m_wan_floor = re.search(r"達\s*(\d+)\s*萬", text)
        if m_wan_floor:
            return int(m_wan_floor.group(1)) * 10000, None

        # Remove commas, then find number sequences
        t = text.replace(",", "")
        # Extract digit runs possibly followed by 萬 (wan = 10000)
        nums: list[int] = []
        for m in re.finditer(r"(\d+)(萬)?", t):
            n = int(m.group(1))
            if m.group(2):
                n *= 10000
            nums.append(n)

        # Filter to plausible monthly salary values
        nums = [n for n in nums if 10000 <= n <= 100_000_000]
        if not nums:
            return None, None

        if is_yearly:
            nums = [n // 12 for n in nums]

        if len(nums) >= 2:
            return nums[0], nums[1]
        return nums[0], None
