from __future__ import annotations

import base64
import logging
import re
import urllib.parse
from datetime import date
from typing import Any

from bs4 import BeautifulSoup, Tag
from playwright.sync_api import Page, sync_playwright
from pydantic import ValidationError

from tools.crawlers.base_crawler import BaseCrawler
from tools.schemas import Criteria, Job

logger = logging.getLogger(__name__)

BASE_URL = "https://job.taiwanjobs.gov.tw"
LANDING_URL = f"{BASE_URL}/Internet/Index/Index.aspx"

# <k>keyword</k> highlight markers that ejob wraps around the matched word
K_TAG_RE = re.compile(r"</?k>")


class CrawlerEjob(BaseCrawler):
    """台灣就業通 (TaiwanJobs) crawler using Playwright.

    The site is an ASP.NET Web Forms app. Search is driven by filling a
    form input and clicking a button (URL params don't reliably work).
    """

    platform_name = "ejob"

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
                if not self._submit_search(page, keyword):
                    return []

                for page_num in range(1, max_pages + 1):
                    self._throttle()
                    try:
                        page_jobs = self._parse_current_page(page)
                    except Exception as e:
                        logger.warning("ejob page %d parse failed: %s", page_num, e)
                        break
                    jobs.extend(page_jobs)
                    if page_num < max_pages:
                        if not self._goto_next_page(page, page_num):
                            break
            finally:
                browser.close()
        return jobs

    def _submit_search(self, page: Page, keyword: str) -> bool:
        """Fill the keyword on the landing page and click search."""
        try:
            page.goto(LANDING_URL, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1500)
            page.fill("#CPH1_SearchBar_txtKeyword", keyword)
            with page.expect_navigation(wait_until="domcontentloaded", timeout=30000):
                page.click('button[id*="btnSearch"]')
            # Wait for job cards to render
            page.wait_for_selector("figure.t-card", timeout=15000)
            page.wait_for_timeout(1500)
            return True
        except Exception as e:
            logger.warning("ejob submit_search failed: %s", e)
            return False

    def _goto_next_page(self, page: Page, current_page: int) -> bool:
        """Navigate to the next results page. Best-effort — ejob uses
        ASP.NET postback links; we look for 'Next' / 下一頁 button."""
        try:
            next_btn = page.query_selector('a:has-text("下一頁")')
            if not next_btn:
                return False
            with page.expect_navigation(wait_until="domcontentloaded", timeout=30000):
                next_btn.click()
            page.wait_for_selector("figure.t-card", timeout=15000)
            page.wait_for_timeout(1500)
            return True
        except Exception as e:
            logger.debug("ejob next page failed: %s", e)
            return False

    def _parse_current_page(self, page: Page) -> list[Job]:
        html = page.content()
        soup = BeautifulSoup(html, "html.parser")
        cards = soup.find_all("figure", class_="t-card")
        logger.info("ejob: %d cards found", len(cards))

        jobs: list[Job] = []
        for card in cards:
            try:
                jobs.append(self._parse_card(card))
            except (ValidationError, ValueError, AttributeError) as e:
                logger.debug("skipping malformed ejob card: %s", e)
        return jobs

    def _parse_card(self, card: Tag) -> Job:
        # Title anchor
        title_a = card.find("a", class_="t-card-title")
        if not title_a:
            raise ValueError("no .t-card-title")
        title = self._clean_keyword_marks(title_a.get_text(strip=True))

        # URL: prefer decoding the base64 `jl` param to get the real detail URL.
        # Fallback: use the raw tracking URL.
        raw_href = title_a.get("href", "")
        url = self._decode_job_url(raw_href)

        # job_id: try from an apply button's data-hireid attribute
        job_id = ""
        apply_btn = card.find(attrs={"data-hireid": True})
        if apply_btn:
            job_id = apply_btn.get("data-hireid", "")
        if not job_id:
            # Fallback: parse from the decoded URL's HIRE_ID param
            m = re.search(r"HIRE_ID=(\d+)", url)
            if m:
                job_id = m.group(1)
        if not job_id:
            raise ValueError("no job id")
        job_id = f"ejob-{job_id}"

        # Posted date: text.t-list-date like "04/14"
        date_el = card.find(class_="t-list-date")
        posted = None
        if date_el:
            dm = re.match(r"(\d{1,2})\s*/\s*(\d{1,2})", date_el.get_text(strip=True))
            if dm:
                try:
                    today = date.today()
                    candidate = date(today.year, int(dm.group(1)), int(dm.group(2)))
                    if candidate > today:
                        candidate = date(today.year - 1, int(dm.group(1)), int(dm.group(2)))
                    posted = candidate
                except ValueError:
                    pass

        # Company
        company_a = card.find("a", class_="t-card-comp-name")
        company = company_a.get_text(strip=True) if company_a else ""

        # Location (li.t-card-area)
        area_el = card.find(class_="t-card-area")
        location = area_el.get_text(strip=True) if area_el else ""

        # Salary (text.t-money)
        money_el = card.find(class_="t-money")
        salary_text = money_el.get_text(strip=True) if money_el else ""
        salary_min, salary_max = self._parse_salary(salary_text)

        # Experience / Education
        exp_el = card.find(class_="t-card-workexp")
        experience = exp_el.get_text(strip=True) if exp_el else None
        edu_el = card.find(class_="t-card-edu")
        education = edu_el.get_text(strip=True) if edu_el else None

        # Description
        desc_el = card.find(class_="t-list-substance")
        description = ""
        if desc_el:
            # Replace <br> with newlines before extracting text
            for br in desc_el.find_all("br"):
                br.replace_with("\n")
            description = desc_el.get_text(strip=True)
            description = self._clean_keyword_marks(description)
        if len(description) > 1500:
            description = description[:1500] + "..."

        return Job(
            id=job_id,
            platform="ejob",
            title=title,
            company=company,
            salary_min=salary_min,
            salary_max=salary_max,
            location=location,
            experience=experience,
            education=education,
            skills=[],
            description=description or title,
            url=url,
            posted_date=posted,
        )

    @staticmethod
    def _clean_keyword_marks(text: str) -> str:
        """Remove <k>…</k> highlight wrappers left by ejob's search renderer."""
        return K_TAG_RE.sub("", text).strip()

    @staticmethod
    def _decode_job_url(raw_href: str) -> str:
        """ejob tracking URLs look like:
          jobQuery_result_statistic.ashx?jl=<base64-encoded real URL>
        Decode to the underlying JobDetail.aspx URL if possible.
        """
        if not raw_href:
            return BASE_URL
        # Normalize to absolute first
        if raw_href.startswith("http"):
            abs_url = raw_href
        elif raw_href.startswith("/"):
            abs_url = BASE_URL + raw_href
        else:
            abs_url = f"{BASE_URL}/Internet/Index/{raw_href}"

        # Try to extract and decode `jl` param
        try:
            parsed = urllib.parse.urlparse(abs_url)
            qs = urllib.parse.parse_qs(parsed.query)
            jl = qs.get("jl", [""])[0]
            if jl:
                # Pad base64 if needed
                pad = len(jl) % 4
                if pad:
                    jl += "=" * (4 - pad)
                decoded = base64.urlsafe_b64decode(jl).decode("utf-8", errors="ignore")
                # Strip garbage chars
                decoded = decoded.strip()
                if decoded.startswith("http"):
                    return decoded
        except Exception:
            pass
        return abs_url

    @staticmethod
    def _parse_salary(text: str | None) -> tuple[int | None, int | None]:
        """Parse ejob salary strings like:
          '月薪 30,000 ~ 38,000 元'           → (30000, 38000)
          '依學經歷、證照核薪(每月經常性薪資達4萬元以上)' → (40000, None)
          '時薪 183 元'                        → (None, None)  # hourly
          '面議'                               → (None, None)
        """
        if not text or "面議" in text:
            return None, None
        # Hourly wages are not useful for monthly-based matching
        if "時薪" in text:
            return None, None

        # Check for "達N萬" (at least N × 10000) pattern
        wan_floor = re.search(r"達\s*(\d+)\s*萬", text)
        if wan_floor and "年薪" not in text:
            return int(wan_floor.group(1)) * 10000, None

        is_yearly = "年薪" in text
        t = text.replace(",", "")
        nums = [int(n) for n in re.findall(r"\d+", t)]
        nums = [n for n in nums if 10000 <= n <= 100_000_000]
        if not nums:
            return None, None
        if is_yearly:
            nums = [n // 12 for n in nums]
        if len(nums) >= 2:
            return nums[0], nums[1]
        return nums[0], None
