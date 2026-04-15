from __future__ import annotations

import logging
import re
from typing import Any

import requests
from bs4 import BeautifulSoup, Tag
from pydantic import ValidationError

from tools.crawlers.base_crawler import BaseCrawler
from tools.schemas import Criteria, Job

logger = logging.getLogger(__name__)

BASE_URL = "https://www.cake.me"
SEARCH_URL = "https://www.cake.me/jobs"

# Cake uses CSS Modules with hashed classnames. We can't rely on the full
# class name staying stable across deploys, so we match by suffix only.
CARD_CLASS_RE = re.compile(r"JobSearchItem-module-scss-module___\w+__container$")
CLASS_SUFFIX_RE = re.compile(
    r"JobSearchItem-module-scss-module___\w+__(\w+)$"
)


def _class_with_suffix(suffix: str) -> re.Pattern[str]:
    return re.compile(rf"JobSearchItem-module-scss-module___\w+__{suffix}$")


class CrawlerCake(BaseCrawler):
    """Cake (cake.me) crawler.

    Parses server-rendered HTML (the page is a Next.js app but the initial
    server response includes all job cards). No JS execution needed.
    """

    platform_name = "cake"

    def search(self, keyword: str, max_pages: int = 3) -> list[Job]:
        jobs: list[Job] = []
        for page in range(1, max_pages + 1):
            self._throttle()
            try:
                page_jobs = self._fetch_page(keyword, page)
            except requests.RequestException as e:
                logger.warning("cake page %d fetch failed: %s", page, e)
                break
            if not page_jobs:
                logger.info("cake page %d returned 0 jobs, stopping.", page)
                break
            jobs.extend(page_jobs)
        return jobs

    def _fetch_page(self, keyword: str, page: int) -> list[Job]:
        params = {"q": keyword}
        if page > 1:
            params["page"] = str(page)
        resp = requests.get(
            SEARCH_URL, params=params, headers=self._headers(),
            timeout=20, allow_redirects=True,
        )
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        cards = soup.find_all(class_=CARD_CLASS_RE)
        logger.info("cake page %d: %d cards", page, len(cards))

        jobs: list[Job] = []
        for card in cards:
            try:
                jobs.append(self._parse_card(card))
            except (ValidationError, ValueError, AttributeError) as e:
                logger.debug("skipping malformed cake card: %s", e)
        return jobs

    def _parse_card(self, card: Tag) -> Job:
        # Title + job URL
        title_a = card.find("a", class_=_class_with_suffix("jobTitle"))
        if not title_a:
            raise ValueError("no jobTitle anchor")
        title = title_a.get_text(strip=True)
        href = title_a.get("href", "")
        if not href:
            raise ValueError("no job href")
        url = href if href.startswith("http") else BASE_URL + href

        # Stable id: derive from the URL path
        # e.g. /companies/swag/jobs/data-team-engineer → "swag/data-team-engineer"
        path_match = re.search(r"/companies/([^/]+)/jobs/([^/?#]+)", href)
        if path_match:
            job_id = f"cake-{path_match.group(1)}/{path_match.group(2)}"
        else:
            # Fallback: hash the href
            import hashlib
            job_id = f"cake-{hashlib.sha1(href.encode()).hexdigest()[:12]}"

        # Company
        company_a = card.find("a", class_=_class_with_suffix("companyName"))
        company = company_a.get_text(strip=True) if company_a else ""

        # Description (text block, may include the literal "Description" prefix)
        desc_el = card.find(class_=_class_with_suffix("description"))
        description = ""
        if desc_el:
            description = desc_el.get_text(strip=True, separator=" ")
            # Strip leading "Description" prefix if present
            if description.lower().startswith("description"):
                description = description[len("description"):].lstrip(":： ").strip()

        # Features: 5 sibling divs in fixed order
        #   [0] openings/type/seniority  (e.g. "1・全職・中高階")
        #   [1] location                 (e.g. "台北市, 台灣")
        #   [2] salary                   (e.g. "面議" or "TWD 70,000+/月")
        #   [3] experience requirement   (e.g. "需具備 3 年以上工作經驗")
        #   [4] management responsibility
        features_el = card.find(class_=_class_with_suffix("features"))
        location, salary_text, experience = "", "", None
        if features_el:
            feature_items: list[str] = []
            for child in features_el.find_all("div", recursive=False):
                t = child.get_text(strip=True, separator=" ")
                if t:
                    feature_items.append(t)
            # Heuristic: find location, salary, experience by content signatures
            for item in feature_items:
                if not location and ("台" in item or "," in item or "Taipei" in item or "Taiwan" in item):
                    # Skip the first "1・全職・中高階"-style item
                    if "・" not in item or len(item) < 12:
                        location = item
                elif not salary_text and ("面議" in item or "TWD" in item or "USD" in item or "$" in item or "月" in item or "年薪" in item):
                    salary_text = item
                elif not experience and ("年" in item and ("工作" in item or "經驗" in item)):
                    experience = item

            # If we still don't have a location, fall back to features item 1
            if not location and len(feature_items) >= 2:
                location = feature_items[1]

        salary_min, salary_max = self._parse_salary(salary_text)

        return Job(
            id=job_id,
            platform="cake",
            title=title,
            company=company,
            salary_min=salary_min,
            salary_max=salary_max,
            location=location,
            experience=experience,
            education=None,
            skills=[],
            description=description or title,
            url=url,
            posted_date=None,
        )

    @staticmethod
    def _parse_salary(text: str | None) -> tuple[int | None, int | None]:
        """Extract monthly TWD salary range from Cake's free-form salary text.

        Cake salary strings are varied — this covers the common TWD cases and
        returns (None, None) for everything else (including "面議").
        """
        if not text or "面議" in text:
            return None, None

        # Normalize: remove commas
        t = text.replace(",", "")
        is_yearly = "年" in t
        is_usd = "USD" in t or "$" in t and "TWD" not in t

        nums = [int(n) for n in re.findall(r"\d+", t)]
        # Filter to reasonable salary values
        nums = [n for n in nums if 10000 <= n <= 100_000_000]
        if not nums:
            return None, None

        # Convert yearly → monthly (rough: divide by 12)
        if is_yearly:
            nums = [n // 12 for n in nums]
        # Convert USD → TWD (rough: × 32); skip if we can't tell
        if is_usd:
            nums = [n * 32 for n in nums]

        if len(nums) >= 2:
            return nums[0], nums[1]
        return nums[0], None


if __name__ == "__main__":
    # Sanity check: python tools/crawlers/crawler_cake.py
    import logging as _logging
    _logging.basicConfig(level=_logging.INFO)

    criteria = Criteria.model_validate({
        "keywords": ["data engineer"],
        "salary": {"min": 0},
        "locations": [],
        "experience_years": [0, 20],
        "platforms": ["cake"],
        "max_pages_per_platform": 1,
        "request_delay_sec": 1.0,
    })
    crawler = CrawlerCake(criteria)
    jobs = crawler.search("data engineer", max_pages=1)
    print(f"\nFetched {len(jobs)} jobs")
    for j in jobs[:5]:
        print(f"  [{j.id}] {j.title[:60]} @ {j.company[:30]}")
        print(f"    loc={j.location} salary={j.salary_min}-{j.salary_max} exp={j.experience}")
