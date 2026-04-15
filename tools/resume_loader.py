from __future__ import annotations

import hashlib
from pathlib import Path


def load_resume(
    path: str | Path | None = None,
    candidate: str | None = None,
) -> str:
    """Read the user's resume markdown file.

    Resolution order:
      1. explicit ``path`` argument
      2. ``profile/<candidate>/resume.md`` if ``candidate`` is given
      3. legacy ``profile/resume.md`` fallback

    Raises FileNotFoundError if missing, ValueError if empty.
    """
    if path is not None:
        p = Path(path)
    elif candidate is not None:
        p = Path("profile") / candidate / "resume.md"
    else:
        p = Path("profile/resume.md")

    if not p.exists():
        raise FileNotFoundError(
            f"Resume not found at {p}. "
            f"Please create profile/{candidate}/resume.md"
            if candidate
            else f"Resume not found at {p}. Copy profile/resume.example.md "
            f"to profile/resume.md and fill it in."
        )
    text = p.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"Resume at {p} is empty.")
    return text


def resume_hash(resume_text: str) -> str:
    """Stable 16-char hash of resume content for cache invalidation."""
    return hashlib.sha256(resume_text.encode("utf-8")).hexdigest()[:16]
