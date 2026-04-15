from __future__ import annotations

"""Append-only usage log for every Claude API call.

Each call is written as one JSON line to ``.tmp/usage.jsonl``.
The file is created on first write; the ``.tmp/`` directory is
created automatically.

Schema per line::

    {
        "ts":             "2026-04-15T10:30:00.123456",   # ISO-8601 UTC
        "model":          "claude-sonnet-4-6",
        "input_tokens":   45,
        "output_tokens":  312,
        "cache_read":     8200,
        "cache_write":    0,
        "latency_ms":     1480,
        "cost_usd":       0.0134,
        "job_id":         "104_12345678",                 # optional
        "platform":       "104"                           # optional
    }

Quick summary::

    from tools.usage_log import UsageLogger
    logger = UsageLogger()
    logger.log(usage, cost_usd=0.013, job_id=job.id, platform=job.platform)
    print(logger.summary())
"""

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from tools.claude_client import Usage

_DEFAULT_LOG_PATH = Path(".tmp/usage.jsonl")
_write_lock = threading.Lock()


class UsageLogger:
    def __init__(self, log_path: Path = _DEFAULT_LOG_PATH):
        self._path = log_path

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    def log(
        self,
        usage: Usage,
        cost_usd: float,
        job_id: str | None = None,
        platform: str | None = None,
        candidate: str | None = None,
    ) -> None:
        """Append one usage record to the log (thread-safe)."""
        record = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "model": usage.model,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cache_read": usage.cache_read_tokens,
            "cache_write": usage.cache_write_tokens,
            "latency_ms": usage.latency_ms,
            "cost_usd": round(cost_usd, 6),
        }
        if job_id is not None:
            record["job_id"] = job_id
        if platform is not None:
            record["platform"] = platform
        if candidate is not None:
            record["candidate"] = candidate

        self._path.parent.mkdir(parents=True, exist_ok=True)
        with _write_lock:
            with self._path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    # ------------------------------------------------------------------
    # Read / summarise
    # ------------------------------------------------------------------

    def read_all(self) -> list[dict]:
        """Return all records as a list of dicts (empty if file missing)."""
        if not self._path.exists():
            return []
        records = []
        with self._path.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        records.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass
        return records

    def summary(self) -> dict:
        """Aggregate totals across all logged records."""
        records = self.read_all()
        if not records:
            return {"records": 0}

        total_cost = sum(r.get("cost_usd", 0.0) for r in records)
        total_input = sum(r.get("input_tokens", 0) for r in records)
        total_output = sum(r.get("output_tokens", 0) for r in records)
        total_cache_read = sum(r.get("cache_read", 0) for r in records)
        total_cache_write = sum(r.get("cache_write", 0) for r in records)
        total_tokens = total_input + total_output + total_cache_read + total_cache_write
        cache_hit_rate = (
            total_cache_read / (total_cache_read + total_input + total_cache_write)
            if (total_cache_read + total_input + total_cache_write) > 0
            else 0.0
        )
        avg_latency = (
            sum(r.get("latency_ms", 0) for r in records) / len(records)
        )

        # Per-model breakdown
        by_model: dict[str, dict] = {}
        for r in records:
            m = r.get("model", "unknown")
            if m not in by_model:
                by_model[m] = {"calls": 0, "cost_usd": 0.0}
            by_model[m]["calls"] += 1
            by_model[m]["cost_usd"] = round(
                by_model[m]["cost_usd"] + r.get("cost_usd", 0.0), 6
            )

        return {
            "records": len(records),
            "total_cost_usd": round(total_cost, 4),
            "total_tokens": total_tokens,
            "cache_hit_rate": round(cache_hit_rate, 3),
            "avg_latency_ms": round(avg_latency),
            "by_model": by_model,
        }

    def print_summary(self) -> None:
        """Print a human-readable summary to stdout."""
        s = self.summary()
        if s["records"] == 0:
            print("  (no usage records yet)")
            return
        print(f"  calls logged:      {s['records']}")
        print(f"  total cost:        ${s['total_cost_usd']:.4f}")
        print(f"  total tokens:      {s['total_tokens']:,}")
        print(f"  cache hit rate:    {s['cache_hit_rate'] * 100:.1f}%")
        print(f"  avg latency:       {s['avg_latency_ms']} ms")
        if s.get("by_model"):
            for model, stats in s["by_model"].items():
                print(f"    {model}: {stats['calls']} calls, ${stats['cost_usd']:.4f}")
