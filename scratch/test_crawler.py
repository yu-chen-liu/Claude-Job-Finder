"""Reusable multi-platform crawler test tool.

Single entry point for testing any platform crawler + end-to-end
matching pipeline. Supports one or all platforms in one run.

Usage examples:
  python scratch/test_crawler.py                          # default: all platforms, single-stage Sonnet match top 3
  python scratch/test_crawler.py --platform 104           # test just 104
  python scratch/test_crawler.py --no-match               # crawl only, no Claude (free)
  python scratch/test_crawler.py --platform 104 --inspect # dump raw 104 API JSON for debugging
  python scratch/test_crawler.py --two-stage              # Haiku filter → Sonnet deep analysis (saves $$)
  python scratch/test_crawler.py --two-stage --keyword python --pages 2
  python scratch/test_crawler.py --sequential             # disable parallel crawling
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

# Windows cmd cp950 → UTF-8 for emoji + CJK
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv

load_dotenv(PROJECT_ROOT / ".env")

from tools.crawlers.base_crawler import BaseCrawler
from tools.crawlers.crawler_104 import Crawler104
from tools.crawlers.crawler_1111 import Crawler1111
from tools.crawlers.crawler_cake import CrawlerCake
from tools.crawlers.crawler_ejob import CrawlerEjob
from tools.criteria_loader import load_criteria
from tools.rate_limiter import RateLimiter
from tools.resume_loader import load_resume
from tools.schemas import Criteria
from tools.storage import RunStorage
from tools.usage_log import UsageLogger

# ---- Platform registry ----
# Add new crawlers here. Key = platform id (matches criteria.platforms).
PLATFORMS: dict[str, type[BaseCrawler]] = {
    "104": Crawler104,
    "cake": CrawlerCake,
    "1111": Crawler1111,
    "ejob": CrawlerEjob,
}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Multi-platform crawler test tool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "--platform",
        choices=list(PLATFORMS.keys()) + ["all"],
        default=None,
        help="platform to test (default: all enabled in criteria.yaml)",
    )
    p.add_argument("--keyword", help="search keyword (default: first in criteria.yaml)")
    p.add_argument("--pages", type=int, default=1, help="pages to crawl per platform (default: 1)")
    p.add_argument("--top", type=int, default=3, help="jobs to match via Sonnet (default: 3)")
    p.add_argument("--no-match", action="store_true", help="skip Claude matching (free)")
    p.add_argument(
        "--two-stage",
        action="store_true",
        help="use Haiku Stage 1 filter + Sonnet Stage 2 (cheaper on bulk runs)",
    )
    p.add_argument(
        "--sequential",
        action="store_true",
        help="run crawlers one-by-one instead of in parallel (debugging)",
    )
    p.add_argument("--inspect", action="store_true", help="dump platform-specific debug info and exit")
    p.add_argument("--save-raw", metavar="PATH", help="save raw response to this file (--inspect mode)")
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args()


# ---------- Inspect mode (per-platform debug) ----------


def _inspect_104(keyword: str, save_path: str | None) -> int:
    import requests
    from tools.crawlers.crawler_104 import SEARCH_URL

    print(f"--- inspecting 104 API: keyword='{keyword}' ---\n")
    params = {
        "ro": "0", "kwop": "7", "keyword": keyword,
        "order": "15", "asc": "0", "page": "1", "mode": "s",
    }
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json",
        "Referer": "https://www.104.com.tw/jobs/search/",
    }
    r = requests.get(SEARCH_URL, params=params, headers=headers, timeout=20)
    print(f"URL:          {r.url}")
    print(f"Status:       {r.status_code}")
    print(f"Content-Type: {r.headers.get('content-type')}")
    print(f"Body length:  {len(r.text)}\n")

    try:
        payload = r.json()
    except Exception as e:
        print(f"ERROR: response is not JSON ({e})")
        print(r.text[:500])
        return 1

    print(f"Top-level keys: {list(payload.keys())}")
    data = payload.get("data", [])
    if isinstance(data, dict):
        data = data.get("list", [])
    print(f"Jobs in page:   {len(data)}\n")

    if save_path:
        Path(save_path).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"Raw response saved to: {save_path}")

    if data:
        print("=== first job: all keys ===")
        for k in sorted(data[0].keys()):
            v = str(data[0][k]).replace("\n", " ")[:120]
            print(f"  {k}: {v}")
    return 0


def _inspect_cake(keyword: str, save_path: str | None) -> int:
    import re as _re
    import requests
    from bs4 import BeautifulSoup
    from tools.crawlers.crawler_cake import CARD_CLASS_RE, SEARCH_URL

    print(f"--- inspecting Cake HTML: keyword='{keyword}' ---\n")
    params = {"q": keyword}
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html",
        "Accept-Language": "zh-TW,zh;q=0.9",
    }
    r = requests.get(SEARCH_URL, params=params, headers=headers, timeout=20, allow_redirects=True)
    print(f"URL:          {r.url}")
    print(f"Status:       {r.status_code}")
    print(f"Content-Type: {r.headers.get('content-type')}")
    print(f"Body length:  {len(r.text)}\n")

    soup = BeautifulSoup(r.text, "html.parser")
    cards = soup.find_all(class_=CARD_CLASS_RE)
    print(f"Cards found: {len(cards)}")

    if save_path:
        Path(save_path).write_text(r.text, encoding="utf-8")
        print(f"Raw HTML saved to: {save_path}")

    if cards:
        first = cards[0]
        print("\n=== first card: elements with JobSearchItem classes ===")
        suffix_re = _re.compile(r"JobSearchItem-module-scss-module___\w+__(\w+)$")
        for el in first.find_all(class_=True):
            for cls in el.get("class", []):
                m = suffix_re.search(cls)
                if m:
                    suffix = m.group(1)
                    text = el.get_text(strip=True, separator=" ")[:120]
                    print(f"  .{suffix:20s}: {text}")
                    break
    return 0


INSPECTORS = {"104": _inspect_104, "cake": _inspect_cake}


# ---------- Crawler and match modes ----------


def _run_crawl(
    platform_id: str, keyword: str, pages: int, criteria: Criteria
) -> list:
    """Run one platform's crawler and return its jobs. Exceptions are
    caught and logged — a single platform failure must not kill the
    rest of the run (`return_exceptions=True` style behavior)."""
    crawler_cls = PLATFORMS[platform_id]
    crawler = crawler_cls(criteria)
    try:
        return crawler.search(keyword, max_pages=pages)
    except Exception as e:
        logging.getLogger(__name__).warning(
            "crawler %s raised %s: %s", platform_id, type(e).__name__, e
        )
        return []


def _crawl_all(
    platforms: list[str],
    keyword: str,
    pages: int,
    criteria: Criteria,
    parallel: bool = True,
) -> dict[str, list]:
    """Crawl all requested platforms, optionally in parallel.

    Parallel mode uses ThreadPoolExecutor — safe because all crawlers
    are I/O-bound (requests / Playwright). A failure in one crawler is
    isolated to that platform's result being an empty list.
    """
    results: dict[str, list] = {}
    if not parallel or len(platforms) <= 1:
        for p in platforms:
            results[p] = _run_crawl(p, keyword, pages, criteria)
        return results

    with ThreadPoolExecutor(max_workers=len(platforms)) as executor:
        future_to_platform = {
            executor.submit(_run_crawl, p, keyword, pages, criteria): p
            for p in platforms
        }
        for future in as_completed(future_to_platform):
            p = future_to_platform[future]
            try:
                results[p] = future.result()
            except Exception as e:
                logging.getLogger(__name__).warning(
                    "crawler %s thread failed: %s", p, e
                )
                results[p] = []
    # Preserve input order for deterministic display
    return {p: results.get(p, []) for p in platforms}


def cmd_crawl_only(
    platforms: list[str],
    keyword: str,
    pages: int,
    criteria: Criteria,
    parallel: bool = True,
) -> int:
    mode = "parallel" if parallel and len(platforms) > 1 else "sequential"
    print(f"\n--- crawl only ({mode}) — keyword='{keyword}', pages={pages} ---")
    start = time.time()
    per_platform = _crawl_all(platforms, keyword, pages, criteria, parallel=parallel)
    elapsed = time.time() - start

    overall = 0
    for p, jobs in per_platform.items():
        print(f"\n[{p}] {len(jobs)} jobs")
        if not jobs:
            overall = 1
            continue
        for i, j in enumerate(jobs[:5], 1):
            salary = "面議"
            if j.salary_min and j.salary_max:
                salary = f"{j.salary_min:,}–{j.salary_max:,}"
            elif j.salary_min:
                salary = f"{j.salary_min:,}+"
            print(f"  [{i}] {j.title[:60]}")
            print(f"      {j.company[:45]} | {j.location[:30]} | {salary}")
            print(f"      {j.url}")
        if len(jobs) > 5:
            print(f"  ... and {len(jobs) - 5} more")

    total = sum(len(v) for v in per_platform.values())
    print(f"\n✓ total: {total} jobs across {len(platforms)} platforms in {elapsed:.1f}s")
    return overall


def _round_robin_select(
    per_platform_jobs: dict[str, list], platforms: list[str], n: int
) -> list:
    """Interleave jobs across platforms so small platforms get represented."""
    selected: list = []
    max_len = max((len(j) for j in per_platform_jobs.values()), default=0)
    for i in range(max_len):
        for p in platforms:
            if i < len(per_platform_jobs[p]):
                selected.append(per_platform_jobs[p][i])
                if len(selected) >= n:
                    return selected
    return selected


def cmd_full_e2e(
    platforms: list[str],
    keyword: str,
    pages: int,
    top_n: int,
    criteria: Criteria,
    two_stage: bool = False,
    parallel: bool = True,
) -> int:
    from tools.matcher_agent import MatcherAgent

    usage_logger = UsageLogger()
    limiter = RateLimiter(max_rpm=60, max_concurrent=criteria.concurrent_claude_calls)
    mode = "two-stage (Haiku + Sonnet)" if two_stage else "single-stage (Sonnet only)"
    crawl_mode = "parallel" if parallel and len(platforms) > 1 else "sequential"
    print("=" * 72)
    print(f"Full pipeline test — platforms: {platforms}")
    print(f"Matching mode: {mode}")
    print(f"Crawl mode:    {crawl_mode}")
    print("=" * 72)

    resume = load_resume()
    print(f"\n[1/5] Profile loaded: {len(resume)} resume chars, keywords={criteria.keywords}")

    # Crawl all platforms (possibly in parallel)
    print(f"\n[2/5] Crawling: keyword='{keyword}', pages={pages}")
    crawl_start = time.time()
    per_platform_jobs = _crawl_all(platforms, keyword, pages, criteria, parallel=parallel)
    crawl_elapsed = time.time() - crawl_start

    per_platform_counts: dict[str, int] = {}
    for p in platforms:
        count = len(per_platform_jobs.get(p, []))
        per_platform_counts[p] = count
        print(f"  {p:6s}: {count} jobs")
    print(f"  crawl time: {crawl_elapsed:.1f}s")

    if not any(per_platform_jobs.values()):
        print("\n✗ no jobs returned from any platform")
        return 1

    # Optional Stage 1 filter: Haiku pre-screens all crawled jobs, only
    # survivors reach Sonnet. Round-robin happens on the survivor pool.
    stage1_cost = 0.0
    stage1_cache_read = 0
    stage1_cache_write = 0
    stage1_input = 0
    stage1_passed_counts: dict[str, int] = {p: 0 for p in platforms}
    # ^^^ initialised here so they are always defined, even when two_stage=False

    if two_stage:
        print(f"\n[3a/5] Stage 1 Haiku filter — threshold={criteria.stage1_threshold}")
        from tools.filter_agent import FilterAgent
        filter_agent = FilterAgent(resume=resume, criteria=criteria, rate_limiter=limiter)

        filtered_per_platform: dict[str, list] = {p: [] for p in platforms}
        total_before = sum(len(v) for v in per_platform_jobs.values())
        processed = 0
        for p in platforms:
            for job in per_platform_jobs[p]:
                processed += 1
                try:
                    result, usage = filter_agent.filter(job)
                except Exception as e:
                    print(f"    [{processed}/{total_before}] [{p}] {job.title[:40]} → ERROR {e}")
                    continue

                # Haiku 4.5 pricing: $1/M input, $5/M output,
                # cache read $0.10/M, cache write $1.25/M
                cost = (
                    usage.input_tokens * 1 / 1_000_000
                    + usage.output_tokens * 5 / 1_000_000
                    + usage.cache_read_tokens * 0.10 / 1_000_000
                    + usage.cache_write_tokens * 1.25 / 1_000_000
                )
                stage1_cost += cost
                stage1_cache_read += usage.cache_read_tokens
                stage1_cache_write += usage.cache_write_tokens
                stage1_input += usage.input_tokens
                usage_logger.log(usage, cost_usd=cost, job_id=job.id, platform=p)

                tag = "✓" if result.passed else "✗"
                print(
                    f"    [{processed}/{total_before}] [{p}] {tag} "
                    f"{result.rough_score:3d} {job.title[:40]} — {result.reason}"
                )

                if result.passed:
                    filtered_per_platform[p].append(job)
                    stage1_passed_counts[p] += 1

        total_passed = sum(len(v) for v in filtered_per_platform.values())
        print(f"\n  Stage 1 result: {total_passed}/{total_before} passed")
        print(f"  Stage 1 cost:   ${stage1_cost:.4f}")
        print(f"  per platform:   {stage1_passed_counts}")

        if total_passed == 0:
            print("\n✗ no jobs passed Stage 1 — try lowering stage1_threshold or broadening keywords")
            return 1

        per_platform_jobs = filtered_per_platform

    # Round-robin interleave across (possibly filtered) pool
    selected = _round_robin_select(per_platform_jobs, platforms, top_n)
    stage_label = "[3b/5]" if two_stage else "[3/5]"
    print(f"\n{stage_label} Stage 2 Sonnet deep analysis — {len(selected)} jobs")
    matcher = MatcherAgent(resume=resume, criteria=criteria, rate_limiter=limiter)

    results: list = []
    total_cost = 0.0
    total_cache_read = total_cache_write = total_input = 0

    for i, job in enumerate(selected, 1):
        print(f"  [{i}/{len(selected)}] [{job.platform}] {job.title[:45]}")
        try:
            match, usage = matcher.match(job)
        except Exception as e:
            print(f"    ✗ ERROR: {type(e).__name__}: {e}")
            continue

        results.append((job, match, usage))
        cost = (
            usage.input_tokens * 3 / 1_000_000
            + usage.output_tokens * 15 / 1_000_000
            + usage.cache_read_tokens * 0.30 / 1_000_000
            + usage.cache_write_tokens * 3.75 / 1_000_000
        )
        total_cost += cost
        total_cache_read += usage.cache_read_tokens
        total_cache_write += usage.cache_write_tokens
        total_input += usage.input_tokens
        usage_logger.log(usage, cost_usd=cost, job_id=job.id, platform=job.platform)

        print(
            f"      score={match.score:3d}  {match.verdict:15s}  → {match.recommendation}"
            f"  (in={usage.input_tokens} cache_r={usage.cache_read_tokens} ${cost:.4f})"
        )

    if not results:
        print("\n✗ No matches completed.")
        return 1

    # Final sorted display
    print(f"\n[4/5] Final Results (sorted by score)")
    print("=" * 72)
    results.sort(key=lambda r: r[1].score, reverse=True)
    for job, match, _ in results:
        print(f"\n★ {match.score:3d} [{match.verdict}] — {match.recommendation}")
        print(f"  [{job.platform}] {job.title}")
        print(f"  @ {job.company}  |  {job.location}")
        if job.salary_min or job.salary_max:
            print(f"  salary: {job.salary_min or '?'}–{job.salary_max or '?'}")
        print(f"  {match.explanation}")
        if match.key_matches:
            print(f"  ✓ matches: {', '.join(match.key_matches[:3])}")
        if match.gaps:
            print(f"  ✗ gaps:    {', '.join(match.gaps[:3])}")
        if match.resume_tips:
            print(f"  💡 tip:     {match.resume_tips[0]}")
        print(f"  🔗 {job.url}")

    total_tokens = total_cache_read + total_cache_write + total_input
    cache_hit_rate = total_cache_read / total_tokens if total_tokens > 0 else 0.0

    # Save run results to .tmp/runs/
    from tools.schemas import MatchedJob as _MatchedJob
    storage = RunStorage()
    matched_jobs = [_MatchedJob(job=j, match=m) for j, m, _ in results]
    run_path = storage.save_run(
        results=matched_jobs,
        keyword=keyword,
        platforms=platforms,
        total_cost=total_cost,
        stage1_cost=stage1_cost if two_stage else 0.0,
        cache_hit_rate=cache_hit_rate,
    )
    print(f"\n💾 結果已儲存:{run_path}")

    print("\n[5/5] " + "=" * 64)
    print("Run Summary")
    print("=" * 72)
    print(f"  crawl mode:       {crawl_mode}")
    print(f"  crawl time:       {crawl_elapsed:.1f}s")
    print(f"  per platform:     {per_platform_counts}")
    if two_stage:
        stage1_total_tokens = stage1_cache_read + stage1_cache_write + stage1_input
        s1_hit_rate = (
            stage1_cache_read / stage1_total_tokens if stage1_total_tokens > 0 else 0.0
        )
        print(
            f"  Stage 1 (Haiku):  {sum(stage1_passed_counts.values())}/"
            f"{sum(per_platform_counts.values())} passed, ${stage1_cost:.4f}"
            f", cache hit {s1_hit_rate * 100:.0f}%"
        )
        print(f"  Stage 1 survivors per platform: {stage1_passed_counts}")
        print(f"  Stage 2 (Sonnet): {len(results)} matched, ${total_cost:.4f}"
              f", cache hit {cache_hit_rate * 100:.0f}%")
        grand_total = stage1_cost + total_cost
        print(f"  TOTAL COST:       ${grand_total:.4f}")
    else:
        print(f"  jobs matched:     {len(results)}")
        print(f"  total cost:       ${total_cost:.4f}")
        print(
            f"  cache hit rate:   {cache_hit_rate * 100:.1f}%  "
            f"(read={total_cache_read}, write={total_cache_write}, raw={total_input})"
        )
        if len(results) > 1:
            if cache_hit_rate >= 0.5:
                print("  ✓ Stage 2 cache working")
            else:
                print("  ⚠ low cache rate — check system prompt size")
    return 0


def main() -> int:
    args = parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )

    criteria = load_criteria()

    # Resolve platform list
    if args.platform == "all" or args.platform is None:
        platforms = [p for p in criteria.platforms if p in PLATFORMS]
        if not platforms:
            # Fallback: all registered
            platforms = list(PLATFORMS.keys())
    else:
        platforms = [args.platform]

    # Resolve keyword
    keyword = args.keyword or (criteria.keywords[0] if criteria.keywords else "data engineer")

    # Dispatch
    if args.inspect:
        if len(platforms) != 1:
            print("✗ --inspect requires exactly one --platform")
            return 1
        p = platforms[0]
        if p not in INSPECTORS:
            print(f"✗ no inspector for platform '{p}'")
            return 1
        return INSPECTORS[p](keyword, args.save_raw)

    parallel = not args.sequential
    if args.no_match:
        return cmd_crawl_only(platforms, keyword, args.pages, criteria, parallel=parallel)

    return cmd_full_e2e(
        platforms, keyword, args.pages, args.top, criteria,
        two_stage=args.two_stage, parallel=parallel,
    )


if __name__ == "__main__":
    sys.exit(main())
