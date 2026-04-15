from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dotenv import load_dotenv

from tools.crawlers.crawler_104 import Crawler104
from tools.crawlers.crawler_1111 import Crawler1111
from tools.crawlers.crawler_cake import CrawlerCake
from tools.crawlers.crawler_ejob import CrawlerEjob
from tools.criteria_loader import load_criteria
from tools.location import location_match
from tools.matcher_agent import MatcherAgent
from tools.rate_limiter import RateLimiter
from tools.resume_loader import load_resume
from tools.schemas import MatchedJob
from tools.notifier import send_run_notification
from tools.report import generate_report
from tools.storage import RunStorage
from tools.usage_log import UsageLogger

logger = logging.getLogger(__name__)


CRAWLERS = {
    "104":  Crawler104,
    "cake": CrawlerCake,
    "1111": Crawler1111,
    "ejob": CrawlerEjob,
}

ALL_PLATFORMS = list(CRAWLERS.keys())


def _list_available_candidates(profile_dir: Path) -> list[str]:
    return sorted(
        d.name for d in profile_dir.iterdir()
        if d.is_dir() and (d / "resume.md").exists()
    )


def resolve_candidate(name: str | None) -> str | None:
    """Return the candidate name to use for this run.

    Priority:
      1. ``--candidate`` CLI argument (``name``)
      2. ``profile/default_candidate.txt``
      3. Legacy flat files ``profile/resume.md`` (returns ``None``)

    Returns ``None`` when legacy flat-file layout is in use.
    Exits with code 1 if resolution fails.
    """
    profile_dir = Path("profile")

    if name:
        if not (profile_dir / name).is_dir():
            print(f"❌ 找不到候選人資料夾：profile/{name}", file=sys.stderr)
            candidates = _list_available_candidates(profile_dir)
            if candidates:
                print(f"   可用候選人：{', '.join(candidates)}", file=sys.stderr)
            else:
                print("   profile/ 下尚無任何候選人資料夾。", file=sys.stderr)
            sys.exit(1)
        return name

    default_file = profile_dir / "default_candidate.txt"
    if default_file.exists():
        default_name = default_file.read_text(encoding="utf-8").strip()
        if default_name:
            if (profile_dir / default_name).is_dir():
                return default_name
            print(
                f"❌ default_candidate.txt 指向 '{default_name}'，但找不到 profile/{default_name}/",
                file=sys.stderr,
            )
            sys.exit(1)

    # Legacy fallback: flat profile/resume.md + profile/criteria.yaml
    if (profile_dir / "resume.md").exists() and (profile_dir / "criteria.yaml").exists():
        return None

    # Nothing found
    print("❌ 未指定候選人，也找不到預設設定。", file=sys.stderr)
    candidates = _list_available_candidates(profile_dir)
    if candidates:
        print(
            f"   請使用 --candidate 指定候選人，或建立 profile/default_candidate.txt\n"
            f"   可用候選人：{', '.join(candidates)}",
            file=sys.stderr,
        )
    else:
        print(
            "   請先建立 profile/<候選人名>/ 資料夾並放入 resume.md 和 criteria.yaml",
            file=sys.stderr,
        )
    sys.exit(1)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Job-Finder v0.2 — multi-platform (104/cake/1111/ejob) single-stage matching"
    )
    p.add_argument(
        "--candidate",
        default=None,
        help="候選人名稱（profile/ 下的子資料夾）。省略則讀 profile/default_candidate.txt",
    )
    p.add_argument(
        "--keyword",
        help="搜尋關鍵字(若省略則用 criteria.yaml 的第一個 keyword)",
    )
    p.add_argument(
        "--pages", type=int, default=None,
        help="爬幾頁(預設讀 criteria.max_pages_per_platform)",
    )
    p.add_argument(
        "--platforms",
        nargs="+",
        choices=ALL_PLATFORMS,
        default=ALL_PLATFORMS,
        metavar="PLATFORM",
        help=f"要爬的平台(預設全部):{', '.join(ALL_PLATFORMS)}",
    )
    p.add_argument(
        "--top", type=int, default=None,
        help="只分析前 N 筆(節省 token)",
    )
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args()


def main() -> int:
    start_time = time.time()
    args = parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )

    load_dotenv()

    # 1. Load profile
    candidate = resolve_candidate(args.candidate)

    try:
        resume = load_resume(candidate=candidate)
        criteria = load_criteria(candidate=candidate)
    except (FileNotFoundError, ValueError) as e:
        print(f"❌ Profile 載入失敗:{e}", file=sys.stderr)
        if not candidate:
            print(
                "\n👉 首次使用請先執行:\n"
                "    cp profile/resume.example.md profile/resume.md\n"
                "    cp profile/criteria.example.yaml profile/criteria.yaml\n"
                "  然後編輯這兩個檔案填入你的資料。\n\n"
                "  或使用多候選人模式:\n"
                "    mkdir profile/<你的名字>\n"
                "    cp profile/resume.example.md profile/<你的名字>/resume.md\n"
                "    cp profile/criteria.example.yaml profile/<你的名字>/criteria.yaml\n"
                "    python run.py --candidate <你的名字>",
                file=sys.stderr,
            )
        return 1

    keyword = args.keyword or (criteria.keywords[0] if criteria.keywords else None)
    if not keyword:
        print("❌ 沒有指定關鍵字,也沒在 criteria.yaml 設定", file=sys.stderr)
        return 1

    pages = args.pages or criteria.max_pages_per_platform
    platforms = args.platforms

    # 2. Crawl all platforms in parallel
    label = f"[{candidate}] " if candidate else ""
    print(f"🔍 {label}搜尋關鍵字:'{keyword}', pages={pages}, 平台:{', '.join(platforms)}\n")

    def crawl_platform(name: str) -> tuple[str, list]:
        crawler = CRAWLERS[name](criteria)
        try:
            result = crawler.search(keyword, max_pages=pages)
            print(f"  ✅ {name:6s}: {len(result)} 筆")
            return name, result
        except Exception as e:
            print(f"  ⚠️  {name:6s}: 爬取失敗 — {e}")
            logger.warning("crawler %s failed: %s", name, e)
            return name, []

    jobs = []
    with ThreadPoolExecutor(max_workers=len(platforms)) as pool:
        futures = {pool.submit(crawl_platform, p): p for p in platforms}
        for fut in as_completed(futures):
            _, platform_jobs = fut.result()
            jobs.extend(platform_jobs)

    print(f"\n✅ 合計爬到 {len(jobs)} 筆職缺\n")
    if not jobs:
        print("沒有結果,結束。")
        return 0

    # 3a. Code-level location pre-filter (before paying for Claude)
    if criteria.locations:
        before_loc = len(jobs)
        jobs = [
            j for j in jobs
            if location_match(j.location, criteria.locations, criteria.remote_ok)
        ]
        dropped = before_loc - len(jobs)
        if dropped:
            print(f"📍 地點篩選:排除 {dropped} 筆不符地點(保留 {len(jobs)} 筆)\n")
        if not jobs:
            print("沒有符合地點條件的職缺,結束。")
            return 0

    if args.top:
        jobs = jobs[: args.top]
        print(f"📋 限制為前 {len(jobs)} 筆進行 Stage 2 分析\n")

    # 3. Match via Claude
    print(f"🤖 啟動媒合分析(Sonnet 4.6)...\n")
    limiter = RateLimiter(
        max_rpm=60,
        max_concurrent=criteria.concurrent_claude_calls,
    )
    matcher = MatcherAgent(resume=resume, criteria=criteria, rate_limiter=limiter)
    usage_logger = UsageLogger()

    results: list[MatchedJob] = []
    total_cost = 0.0
    total_cache_read = 0
    total_input = 0

    for i, job in enumerate(jobs, 1):
        print(f"  [{i}/{len(jobs)}] {job.title[:40]} @ {job.company[:20]}")
        try:
            match, usage = matcher.match(job)
        except Exception as e:
            logger.warning("match failed for %s: %s", job.id, e)
            continue

        results.append(MatchedJob(job=job, match=match))

        # Sonnet 4.6 pricing: $3/M input, $15/M output, cache read ~$0.30/M
        cost = (
            usage.input_tokens * 3 / 1_000_000
            + usage.output_tokens * 15 / 1_000_000
            + usage.cache_read_tokens * 0.30 / 1_000_000
            + usage.cache_write_tokens * 3.75 / 1_000_000  # 1.25x write
        )
        total_cost += cost
        usage_logger.log(usage, cost_usd=cost, job_id=job.id, platform=job.platform, candidate=candidate)
        total_cache_read += usage.cache_read_tokens
        total_input += usage.input_tokens + usage.cache_write_tokens

        print(
            f"      → {match.score:3d} {match.verdict:15s} "
            f"[{match.recommendation:8s}] "
            f"(in={usage.input_tokens}, cached={usage.cache_read_tokens}, "
            f"out={usage.output_tokens}, ${cost:.4f})"
        )

    # 4. Sort & display
    cache_hit_rate = (
        total_cache_read / (total_cache_read + total_input)
        if (total_cache_read + total_input) > 0
        else 0.0
    )
    results.sort(key=lambda r: r.match.score, reverse=True)

    print(f"\n{'='*70}")
    print(f"媒合結果(依分數排序)")
    print(f"{'='*70}\n")
    for r in results:
        print(
            f"★ {r.match.score:3d} [{r.match.verdict}] "
            f"{r.job.title} @ {r.job.company}"
        )
        print(f"    {r.match.explanation}")
        if r.match.key_matches:
            print(f"    ✓ 命中:{', '.join(r.match.key_matches[:3])}")
        if r.match.gaps:
            print(f"    ✗ 落差:{', '.join(r.match.gaps[:3])}")
        print(f"    🔗 {r.job.url}")
        print()

    # 5. Save results to .tmp/runs/ (per-candidate subfolder when candidate is set)
    storage = RunStorage(candidate=candidate)
    run_path = storage.save_run(
        results=results,
        keyword=keyword,
        platforms=platforms,
        total_cost=total_cost,
        cache_hit_rate=cache_hit_rate,
        extra={
            "duration_sec": round(time.time() - start_time, 1),
            **({"candidate": candidate} if candidate else {}),
        },
    )
    print(f"💾 結果已儲存:{run_path}")
    html_path = generate_report(run_path)
    print(f"🌐 HTML 報表:{html_path}")

    # 6. Email notification
    run_meta = json.loads(run_path.with_suffix(".meta.json").read_text(encoding="utf-8"))
    sent = send_run_notification(
        results, run_meta, html_path,
        recipient_override=criteria.notify_email,
    )
    if sent:
        recipient = criteria.notify_email or "NOTIFY_EMAIL"
        print(f"📧 通知信已寄出 → {recipient}")
    else:
        print(f"📧 Email 通知已跳過（未設定 GMAIL_SENDER / GMAIL_APP_PASSWORD / NOTIFY_EMAIL）")

    # 6. Run summary
    print(f"\n{'='*70}")
    print(f"本次執行總結")
    print(f"{'='*70}")
    print(f"  爬取職缺:      {len(jobs)} 筆")
    print(f"  完成分析:      {len(results)} 筆")
    print(f"  總成本:        ${total_cost:.4f}")
    print(f"  快取命中率:    {cache_hit_rate * 100:.1f}%")
    if cache_hit_rate < 0.3 and len(results) > 1:
        print(
            f"  ⚠️  快取命中率偏低。可能原因:system prompt < 2048 tokens,"
            f"或每次呼叫內容不穩定。"
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
