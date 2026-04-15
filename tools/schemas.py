from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl, field_validator

Platform = Literal["104", "cake", "1111", "ejob"]


class SalaryRange(BaseModel):
    min: int
    preferred: int | None = None
    currency: str = "TWD"


class Criteria(BaseModel):
    keywords: list[str]
    exclude_keywords: list[str] = []
    salary: SalaryRange
    locations: list[str]
    remote_ok: bool = True
    experience_years: tuple[int, int]
    industries_avoid: list[str] = []
    platforms: list[Platform]
    max_pages_per_platform: int = 3
    stage1_threshold: int = 50
    stage2_top_n: int | None = None
    concurrent_claude_calls: int = 10
    request_delay_sec: float = 3.0
    notify_email: str | None = None  # 收件人信箱；若空白則改用 .env 的 NOTIFY_EMAIL


class Job(BaseModel):
    id: str
    platform: Platform
    title: str
    company: str
    salary_min: int | None = None
    salary_max: int | None = None
    location: str
    experience: str | None = None
    education: str | None = None
    skills: list[str] = []
    description: str
    url: HttpUrl
    posted_date: date | None = None


class Stage1Result(BaseModel):
    passed: bool
    rough_score: int = Field(ge=0, le=100)
    reason: str


class Stage2Result(BaseModel):
    score: int = Field(ge=0, le=100)
    verdict: Literal["Strong Match", "Good Match", "Partial Match", "Weak Match"]
    explanation: str
    key_matches: list[str]
    gaps: list[str]
    salary_fit: Literal[
        "Above Range", "Within Range", "Below Range", "Not Specified"
    ]
    recommendation: Literal["Apply", "Consider", "Skip"]
    resume_tips: list[str]


class MatchedJob(BaseModel):
    """Job + its Stage 2 analysis result, for display / export."""

    job: Job
    match: Stage2Result


# ---------------------------------------------------------------------------
# Scheduler schemas (used by tools/scheduler.py + profile/schedule.yaml)
# ---------------------------------------------------------------------------


class ScheduleEntry(BaseModel):
    candidate: str
    keyword: str | None = None
    pages: int | None = None
    platforms: list[Platform] | None = None
    schedule: str  # standard 5-field cron expression, e.g. "0 8 * * *"
    timeout_minutes: int = 60  # kill subprocess after this many minutes

    @field_validator("timeout_minutes")
    @classmethod
    def _positive_timeout(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("timeout_minutes 必須大於 0")
        return v


class ScheduleConfig(BaseModel):
    runs: list[ScheduleEntry]
