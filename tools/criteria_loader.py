from __future__ import annotations

from pathlib import Path

import yaml

from tools.schemas import Criteria


def load_criteria(
    path: str | Path | None = None,
    candidate: str | None = None,
) -> Criteria:
    """Read and validate criteria.yaml via Pydantic.

    Resolution order:
      1. explicit ``path`` argument
      2. ``profile/<candidate>/criteria.yaml`` if ``candidate`` is given
      3. legacy ``profile/criteria.yaml`` fallback
    """
    if path is not None:
        p = Path(path)
    elif candidate is not None:
        p = Path("profile") / candidate / "criteria.yaml"
    else:
        p = Path("profile/criteria.yaml")

    if not p.exists():
        raise FileNotFoundError(
            f"Criteria not found at {p}. "
            f"Please create profile/{candidate}/criteria.yaml"
            if candidate
            else f"Criteria not found at {p}. Copy profile/criteria.example.yaml "
            f"to profile/criteria.yaml and fill it in."
        )
    with p.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    if not isinstance(raw, dict):
        raise ValueError(f"Criteria at {p} must be a YAML mapping.")
    return Criteria.model_validate(raw)
