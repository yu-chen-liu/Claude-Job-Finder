from __future__ import annotations

import logging
import re
from datetime import date, datetime
from typing import Any

import requests
from pydantic import ValidationError

from tools.crawlers.base_crawler import BaseCrawler
from tools.schemas import Criteria, Job

logger = logging.getLogger(__name__)

SEARCH_URL = "https://www.104.com.tw/jobs/search/api/jobs"
REFERER_SEARCH = "https://www.104.com.tw/jobs/search/"


class Crawler104(BaseCrawler):
    """104 人力銀行爬蟲(v0.1:僅使用公開 AJAX search 端點)。

    v0.1 scope: 搜尋列表抓取。職缺詳細內容取自列表本身欄位,
    不再額外打 detail endpoint(簡化 + 更穩定)。v0.2 可擴充。
    """

    platform_name = "104"

    def search(self, keyword: str, max_pages: int = 3) -> list[Job]:
        jobs: list[Job] = []
        for page in range(1, max_pages + 1):
            self._throttle()
            try:
                page_jobs = self._fetch_page(keyword, page)
            except requests.RequestException as e:
                logger.warning("104 page %d fetch failed: %s", page, e)
                break
            if not page_jobs:
                logger.info("104 page %d returned 0 jobs, stopping.", page)
                break
            jobs.extend(page_jobs)
        return jobs

    def _fetch_page(self, keyword: str, page: int) -> list[Job]:
        params = {
            "ro": "0",
            "kwop": "7",
            "keyword": keyword,
            "order": "15",  # order by date
            "asc": "0",
            "page": str(page),
            "mode": "s",
        }
        headers = {
            **self._headers(),
            "Referer": REFERER_SEARCH,
        }
        resp = requests.get(SEARCH_URL, params=params, headers=headers, timeout=20)
        resp.raise_for_status()
        payload = resp.json()

        # New API shape (2026+): payload["data"] is a flat list of job dicts.
        # Old API shape was payload["data"]["list"]; keep a defensive fallback.
        raw_data = payload.get("data", [])
        if isinstance(raw_data, dict):
            raw_list = raw_data.get("list", []) or []
        elif isinstance(raw_data, list):
            raw_list = raw_data
        else:
            raw_list = []

        logger.info("104 page %d: %d raw jobs", page, len(raw_list))

        jobs: list[Job] = []
        for raw in raw_list:
            try:
                jobs.append(self._normalize(raw))
            except (ValidationError, ValueError, KeyError) as e:
                logger.debug("skipping malformed 104 job: %s", e)
        return jobs

    def _normalize(self, raw: dict[str, Any]) -> Job:
        job_id = str(raw.get("jobNo") or raw.get("jobNumber") or "").strip()
        if not job_id:
            raise ValueError("missing jobNo")

        title = (raw.get("jobName") or "").strip()
        company = (raw.get("custName") or "").strip()
        location = (raw.get("jobAddrNoDesc") or raw.get("jobAddress") or "").strip()
        description = (raw.get("description") or raw.get("descSnippet") or "").strip()

        # v0.1: experience / education are not in this endpoint's response.
        # Detail endpoint would give us more, but skip it to keep v0.1 simple.
        experience = None
        education = None

        salary_min, salary_max = self._parse_salary(
            raw.get("salaryLow"),
            raw.get("salaryHigh"),
            raw.get("salaryDesc"),
        )

        posted_date = self._parse_date(raw.get("appearDate"))

        link = raw.get("link") or {}
        url = link.get("job") if isinstance(link, dict) else None
        if not url:
            url = f"https://www.104.com.tw/job/{job_id}"
        if url.startswith("//"):
            url = "https:" + url

        return Job(
            id=f"104-{job_id}",
            platform="104",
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
            posted_date=posted_date,
        )

    @staticmethod
    def _parse_salary(
        low: Any, high: Any, desc: Any
    ) -> tuple[int | None, int | None]:
        def to_int(v: Any) -> int | None:
            try:
                n = int(v)
                return n if n > 0 else None
            except (TypeError, ValueError):
                return None

        lo, hi = to_int(low), to_int(high)
        if lo or hi:
            return lo, hi

        # Fallback: try to pull numbers out of salaryDesc like "月薪 40,000~60,000 元"
        if isinstance(desc, str):
            nums = [int(n.replace(",", "")) for n in re.findall(r"(\d[\d,]*)", desc)]
            nums = [n for n in nums if n >= 10000]
            if len(nums) >= 2:
                return nums[0], nums[1]
            if len(nums) == 1:
                return nums[0], None
        return None, None

    @staticmethod
    def _parse_date(raw_date: Any) -> date | None:
        if not raw_date:
            return None
        if isinstance(raw_date, str):
            # Try common formats: "20260415" or "2026/04/15"
            cleaned = raw_date.replace("/", "").replace("-", "")[:8]
            try:
                return datetime.strptime(cleaned, "%Y%m%d").date()
            except ValueError:
                return None
        return None


if __name__ == "__main__":
    # Manual sanity check: python -m tools.crawlers.crawler_104 "data engineer"
    import json
    import sys

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    keyword = sys.argv[1] if len(sys.argv) > 1 else "data engineer"
    pages = int(sys.argv[2]) if len(sys.argv) > 2 else 2

    criteria = Criteria.model_validate({
        "keywords": [keyword],
        "salary": {"min": 0},
        "locations": [],
        "experience_years": [0, 20],
        "platforms": ["104"],
        "max_pages_per_platform": pages,
    })
    crawler = Crawler104(criteria)
    jobs = crawler.search(keyword, max_pages=pages)
    print(f"\nFetched {len(jobs)} jobs.\n")
    for j in jobs[:5]:
        print(f"  [{j.id}] {j.title} @ {j.company} — {j.location}")
        print(f"    salary: {j.salary_min}–{j.salary_max}")
        print(f"    url: {j.url}")
    if len(jobs) > 5:
        print(f"  ... and {len(jobs) - 5} more")
