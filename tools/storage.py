from __future__ import annotations

"""Persist matched-job results to .tmp/runs/.

Each run is saved as two files under ``.tmp/runs/``:

- ``<timestamp>_<keyword>.jsonl``  — one ``MatchedJob`` JSON per line
- ``<timestamp>_<keyword>.meta.json`` — run metadata (cost, cache rate, etc.)

The timestamp prefix makes runs sortable and avoids collisions.

Usage::

    from tools.storage import RunStorage

    storage = RunStorage()
    run_dir = storage.save_run(
        results=matched_jobs,
        keyword="python",
        platforms=["104", "cake"],
        total_cost=0.42,
        stage1_cost=0.05,
        cache_hit_rate=0.73,
    )
    print(f"Saved to {run_dir}")

    # Load back later
    jobs = storage.load_run(run_dir)
"""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tools.schemas import MatchedJob

_RUNS_DIR = Path(".tmp/runs")


class RunStorage:
    def __init__(
        self,
        runs_dir: Path | None = None,
        candidate: str | None = None,
    ):
        if runs_dir is not None:
            self._runs_dir = runs_dir
        elif candidate is not None:
            self._runs_dir = _RUNS_DIR / candidate
        else:
            self._runs_dir = _RUNS_DIR

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    def save_run(
        self,
        results: list[MatchedJob],
        keyword: str,
        platforms: list[str],
        total_cost: float = 0.0,
        stage1_cost: float = 0.0,
        cache_hit_rate: float = 0.0,
        extra: dict[str, Any] | None = None,
    ) -> Path:
        """Write results + metadata to .tmp/runs/.  Returns the .jsonl path."""
        self._runs_dir.mkdir(parents=True, exist_ok=True)

        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        safe_kw = _safe_filename(keyword)
        stem = f"{ts}_{safe_kw}"

        jsonl_path = self._runs_dir / f"{stem}.jsonl"
        meta_path = self._runs_dir / f"{stem}.meta.json"

        # ---- results ----
        with jsonl_path.open("w", encoding="utf-8") as fh:
            for mj in results:
                fh.write(mj.model_dump_json() + "\n")

        # ---- metadata ----
        meta: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "keyword": keyword,
            "platforms": platforms,
            "total_jobs": len(results),
            "total_cost_usd": round(total_cost + stage1_cost, 6),
            "stage1_cost_usd": round(stage1_cost, 6),
            "stage2_cost_usd": round(total_cost, 6),
            "cache_hit_rate": round(cache_hit_rate, 3),
            "score_distribution": _score_distribution(results),
        }
        if extra:
            meta.update(extra)

        meta_path.write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        return jsonl_path

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def load_run(self, jsonl_path: Path) -> list[MatchedJob]:
        """Deserialise a saved .jsonl run back into MatchedJob objects."""
        results: list[MatchedJob] = []
        with jsonl_path.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    results.append(MatchedJob.model_validate_json(line))
        return results

    def list_runs(self) -> list[Path]:
        """Return all saved .jsonl paths sorted newest-first."""
        if not self._runs_dir.exists():
            return []
        return sorted(
            self._runs_dir.glob("*.jsonl"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )

    def latest_run(self) -> Path | None:
        runs = self.list_runs()
        return runs[0] if runs else None


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------


def _safe_filename(text: str, max_len: int = 40) -> str:
    """Convert arbitrary text to a safe filename fragment."""
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in text)
    return safe[:max_len].strip("_") or "run"


def _score_distribution(results: list[MatchedJob]) -> dict[str, int]:
    """Count jobs per recommendation bucket."""
    buckets: dict[str, int] = {"Apply": 0, "Consider": 0, "Skip": 0}
    for mj in results:
        rec = mj.match.recommendation
        buckets[rec] = buckets.get(rec, 0) + 1
    return buckets
