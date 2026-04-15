from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from tools.claude_client import ClaudeClient, Usage
from tools.schemas import Criteria, Job, Stage1Result

if TYPE_CHECKING:
    from tools.rate_limiter import RateLimiter

PROMPT_PATH = Path("agents/filter_agent.md")


class FilterAgent:
    """Stage 1 quick filter via Haiku 4.5.

    Given a job + resume + criteria, return a coarse pass/fail with a
    rough_score in [0, 100]. The idea is to cheaply prune hard-no jobs
    (hit exclude keywords, wrong industry, obviously wrong function)
    before paying for Sonnet's deep analysis in Stage 2.
    """

    def __init__(
        self,
        resume: str,
        criteria: Criteria,
        rate_limiter: "RateLimiter | None" = None,
    ):
        self.resume = resume
        self.criteria = criteria
        # Haiku 4.5 min cacheable prefix = 4096 tokens. The combined
        # filter_agent.md + resume + criteria must exceed that or caching
        # silently fails.
        self.client = ClaudeClient(model="claude-haiku-4-5", rate_limiter=rate_limiter)
        self._system_prompt = self._build_system_prompt()

    def _build_system_prompt(self) -> str:
        if not PROMPT_PATH.exists():
            raise FileNotFoundError(f"Missing {PROMPT_PATH}")
        rubric = PROMPT_PATH.read_text(encoding="utf-8")

        criteria_yaml = yaml.safe_dump(
            self.criteria.model_dump(mode="json"),
            allow_unicode=True,
            sort_keys=True,  # deterministic for caching
        )

        return (
            f"{rubric}\n\n"
            f"---\n\n"
            f"## 候選人履歷\n\n{self.resume}\n\n"
            f"---\n\n"
            f"## 候選人搜尋條件與偏好\n\n"
            f"```yaml\n{criteria_yaml}```\n"
        )

    def filter(self, job: Job) -> tuple[Stage1Result, Usage]:
        """Quickly classify a single job."""
        user_msg = self._format_job(job)
        return self.client.call(
            system_prompt=self._system_prompt,
            user_message=user_msg,
            output_schema=Stage1Result,
            max_tokens=256,  # Stage 1 output is tiny
        )

    @staticmethod
    def _format_job(job: Job) -> str:
        """Compact JD representation for Stage 1 (much shorter than Stage 2).

        Stage 1 only needs the title, company, salary, location, and
        a truncated JD snippet — ~800 tokens max. The full JD is
        reserved for Stage 2 analysis.
        """
        salary = "薪資面議"
        if job.salary_min and job.salary_max:
            salary = f"{job.salary_min:,}–{job.salary_max:,} TWD"
        elif job.salary_min:
            salary = f"{job.salary_min:,}+ TWD"

        # Truncate description aggressively for Stage 1 — we only need
        # enough to identify obvious hard-no signals.
        desc = job.description[:600]
        if len(job.description) > 600:
            desc += "..."

        return (
            f"請評估以下職缺是否值得進入 Stage 2 深度分析,僅輸出 JSON。\n\n"
            f"## 職缺\n"
            f"- 標題:{job.title}\n"
            f"- 公司:{job.company}\n"
            f"- 平台:{job.platform}\n"
            f"- 地點:{job.location}\n"
            f"- 薪資:{salary}\n\n"
            f"## JD 片段\n{desc}\n"
        )
