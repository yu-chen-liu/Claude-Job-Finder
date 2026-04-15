from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from tools.claude_client import ClaudeClient, Usage
from tools.schemas import Criteria, Job, Stage2Result

if TYPE_CHECKING:
    from tools.rate_limiter import RateLimiter

PROMPT_PATH = Path("agents/matcher_agent.md")


class MatcherAgent:
    """Stage 2 deep match analysis via Sonnet 4.6."""

    def __init__(
        self,
        resume: str,
        criteria: Criteria,
        rate_limiter: "RateLimiter | None" = None,
    ):
        self.resume = resume
        self.criteria = criteria
        self.client = ClaudeClient(model="claude-sonnet-4-6", rate_limiter=rate_limiter)
        self._system_prompt = self._build_system_prompt()

    def _build_system_prompt(self) -> str:
        """Compose the cacheable system prompt.

        Structure: matcher_agent.md rubric + resume + criteria.
        All three are stable across a single run, so they form one
        cacheable prefix. JD content goes in the user message and is
        the only per-call variable.
        """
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

    def match(self, job: Job) -> tuple[Stage2Result, Usage]:
        user_msg = self._format_job(job)
        return self.client.call(
            system_prompt=self._system_prompt,
            user_message=user_msg,
            output_schema=Stage2Result,
            max_tokens=2048,
        )

    @staticmethod
    def _format_job(job: Job) -> str:
        salary = "薪資面議"
        if job.salary_min and job.salary_max:
            salary = f"{job.salary_min:,} ~ {job.salary_max:,} TWD"
        elif job.salary_min:
            salary = f"{job.salary_min:,}+ TWD"

        return (
            f"請對以下職缺做媒合分析,僅輸出 JSON。\n\n"
            f"## 職缺\n"
            f"- **標題**:{job.title}\n"
            f"- **公司**:{job.company}\n"
            f"- **平台**:{job.platform}\n"
            f"- **地點**:{job.location}\n"
            f"- **薪資**:{salary}\n"
            f"- **年資要求**:{job.experience or '未註明'}\n"
            f"- **學歷要求**:{job.education or '未註明'}\n"
            f"- **連結**:{job.url}\n\n"
            f"## 職缺內文\n{job.description}\n"
        )
