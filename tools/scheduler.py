from __future__ import annotations

"""Job-Finder 每日排程器。

讀取 profile/schedule.yaml，依設定的 cron 時間為每位候選人執行 run.py。

功能：
  - 逾時保護：每個 run 超過 timeout_minutes 後強制終止
  - 重疊防護：同一候選人的上一次執行尚未結束時跳過本次觸發
  - Health log：每次執行結果記錄到 .tmp/scheduler_health.jsonl
  - 失敗通知：exit_code != 0 或逾時時寄送錯誤 Email
  - 優雅關閉：Ctrl+C 或 SIGTERM 時等待執行中子程序結束
  - 並行執行：多位候選人可同時執行，互不阻塞

使用方式::

    python tools/scheduler.py              # 啟動排程器
    python tools/scheduler.py --dry-run    # 僅列出設定，不實際啟動

Health log schema (.tmp/scheduler_health.jsonl)::

    {
        "ts":           "2026-04-15T08:01:23+00:00",  # UTC ISO 8601
        "candidate":    "alice",
        "status":       "success",                    # success/failed/timeout/skipped
        "exit_code":    0,                             # -1 if killed; null if skipped
        "duration_sec": 142.3,
        "cmd":          ["python", "run.py", "--candidate", "alice"]
    }
"""

import json
import logging
import signal
import subprocess
import sys
import threading
import time
from argparse import ArgumentParser
from datetime import datetime, timezone
from pathlib import Path

import yaml
from apscheduler.executors.pool import ThreadPoolExecutor as APSThreadPoolExecutor
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from tools.notifier import send_error_notification
from tools.schemas import ScheduleConfig, ScheduleEntry

logger = logging.getLogger(__name__)

_SCHEDULE_PATH = Path("profile/schedule.yaml")
_HEALTH_LOG = Path(".tmp/scheduler_health.jsonl")
_TIMEZONE = "Asia/Taipei"
_SHUTDOWN_GRACE_SEC = 30

# ── 共用狀態（執行緒安全） ─────────────────────────────────────────────────────

# 重疊防護：candidate → True 表示目前正在執行
_running: dict[str, bool] = {}
_running_lock = threading.Lock()

# 追蹤執行中的子程序，供優雅關閉使用
_active_procs: list[subprocess.Popen] = []
_procs_lock = threading.Lock()

# Health log 寫入鎖（防止多候選人同時寫入時插斷）
_health_log_lock = threading.Lock()


# ── Health log ────────────────────────────────────────────────────────────────


def _append_health_log(record: dict) -> None:
    """將一筆執行記錄附加到 .tmp/scheduler_health.jsonl（執行緒安全）。"""
    _HEALTH_LOG.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False)
    with _health_log_lock:
        with _HEALTH_LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")


# ── 核心執行函式 ──────────────────────────────────────────────────────────────


def _run_candidate(entry: ScheduleEntry) -> None:
    """排程器觸發時呼叫此函式（在 ThreadPoolExecutor worker 中執行）。"""

    # 1. 重疊防護：若同一候選人的上一次執行尚未結束，跳過本次觸發
    with _running_lock:
        if _running.get(entry.candidate):
            logger.warning(
                "[排程] 跳過：%s 上一次執行尚未結束", entry.candidate
            )
            _append_health_log({
                "ts": datetime.now(timezone.utc).isoformat(),
                "candidate": entry.candidate,
                "status": "skipped",
                "exit_code": None,
                "duration_sec": 0.0,
                "cmd": [],
            })
            return
        _running[entry.candidate] = True

    # 2. 組裝指令
    cmd = [sys.executable, "run.py", "--candidate", entry.candidate]
    if entry.keyword:
        cmd += ["--keyword", entry.keyword]
    if entry.pages:
        cmd += ["--pages", str(entry.pages)]
    if entry.platforms:
        cmd += ["--platforms"] + list(entry.platforms)

    timeout_sec = entry.timeout_minutes * 60
    start = time.monotonic()
    status = "failed"
    exit_code = -1
    proc: subprocess.Popen | None = None

    try:
        logger.info("[排程] 啟動：%s", " ".join(cmd))
        proc = subprocess.Popen(cmd)

        with _procs_lock:
            _active_procs.append(proc)

        try:
            proc.wait(timeout=timeout_sec)
            exit_code = proc.returncode
            status = "success" if exit_code == 0 else "failed"
        except subprocess.TimeoutExpired:
            logger.warning(
                "[排程] 逾時（%d 分鐘）：%s，強制終止",
                entry.timeout_minutes,
                entry.candidate,
            )
            proc.kill()
            proc.wait()  # 等待資源回收
            exit_code = -1
            status = "timeout"

    except Exception as exc:
        logger.error("[排程] 啟動失敗：%s — %s", entry.candidate, exc)
        status = "failed"
        exit_code = -1
    finally:
        duration = round(time.monotonic() - start, 1)

        # 從 active_procs 移除
        if proc is not None:
            with _procs_lock:
                try:
                    _active_procs.remove(proc)
                except ValueError:
                    pass

        # 釋放重疊防護
        with _running_lock:
            _running[entry.candidate] = False

    # 3. 寫入 health log
    record: dict = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "candidate": entry.candidate,
        "status": status,
        "exit_code": exit_code,
        "duration_sec": duration,
        "cmd": cmd,
    }
    _append_health_log(record)
    logger.info(
        "[排程] 完成：%s  status=%s  exit=%s  duration=%.1fs",
        entry.candidate, status, exit_code, duration,
    )

    # 4. 失敗時寄送錯誤通知（嘗試讀取候選人的 notify_email）
    if status in ("failed", "timeout"):
        notify_email: str | None = None
        try:
            from tools.criteria_loader import load_criteria
            crit = load_criteria(candidate=entry.candidate)
            notify_email = crit.notify_email
        except Exception:
            pass  # 無法讀取 criteria 時改用全域 NOTIFY_EMAIL
        send_error_notification(
            candidate=entry.candidate,
            status=status,
            exit_code=exit_code,
            duration_sec=duration,
            cmd=cmd,
            recipient_override=notify_email,
        )


# ── 優雅關閉 ──────────────────────────────────────────────────────────────────


def _setup_shutdown(scheduler: BackgroundScheduler) -> None:
    """註冊信號處理器，確保排程器關閉時子程序能完成或被終止。"""

    def _shutdown(signum, frame):  # noqa: ANN001
        logger.info("[排程] 收到停止信號，正在關閉排程器...")
        scheduler.shutdown(wait=False)

        with _procs_lock:
            procs = list(_active_procs)

        if procs:
            logger.info(
                "[排程] 等待 %d 個執行中的子程序完成（最多 %d 秒）...",
                len(procs), _SHUTDOWN_GRACE_SEC,
            )
            deadline = time.monotonic() + _SHUTDOWN_GRACE_SEC
            for p in procs:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    logger.warning("[排程] 寬限期已到，強制終止剩餘子程序")
                    p.kill()
                    continue
                try:
                    p.wait(timeout=remaining)
                except subprocess.TimeoutExpired:
                    logger.warning("[排程] 子程序逾時，強制終止 PID=%s", p.pid)
                    p.kill()

        logger.info("[排程] 排程器已停止。")
        sys.exit(0)

    # SIGINT（Ctrl+C）在所有平台都可用
    signal.signal(signal.SIGINT, _shutdown)

    # SIGTERM 在 POSIX 平台可用（Windows 無此信號）
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _shutdown)

    # SIGBREAK（Ctrl+Break）為 Windows 特有
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, _shutdown)


# ── 啟動摘要 ──────────────────────────────────────────────────────────────────


def _print_startup_summary(
    scheduler: BackgroundScheduler,
    entries: list[ScheduleEntry],
) -> None:
    print(f"\n{'─' * 62}")
    print(f"  Job-Finder 排程器已啟動（時區：{_TIMEZONE}）")
    print(f"{'─' * 62}")
    for entry in entries:
        job = scheduler.get_job(entry.candidate)
        if job and job.next_run_time:
            next_run = job.next_run_time.strftime("%Y/%m/%d %H:%M %Z")
        else:
            next_run = "（無下次執行時間）"
        print(
            f"  {entry.candidate:<20}  cron={entry.schedule:<15}"
            f"  逾時={entry.timeout_minutes}m  下次：{next_run}"
        )
    print(f"{'─' * 62}")
    print(f"  health log：{_HEALTH_LOG}")
    print(f"  按 Ctrl+C 停止排程器\n")


# ── CLI 入口 ──────────────────────────────────────────────────────────────────


def main() -> None:
    parser = ArgumentParser(description="Job-Finder 每日排程器")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="僅列出排程設定，不實際啟動排程器",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    if not _SCHEDULE_PATH.exists():
        print(
            f"❌ 找不到排程設定：{_SCHEDULE_PATH}\n"
            f"   請複製 profile/schedule.example.yaml → profile/schedule.yaml 並填入設定。",
            file=sys.stderr,
        )
        sys.exit(1)

    raw = yaml.safe_load(_SCHEDULE_PATH.read_text(encoding="utf-8"))
    config = ScheduleConfig.model_validate(raw)

    if not config.runs:
        print("⚠️  schedule.yaml 中沒有任何 runs 設定，排程器結束。")
        return

    # Dry-run 模式：列出設定後結束
    if args.dry_run:
        print("\n[dry-run] 以下為排程設定（不會實際執行）：\n")
        for entry in config.runs:
            cmd = [sys.executable, "run.py", "--candidate", entry.candidate]
            if entry.keyword:
                cmd += ["--keyword", entry.keyword]
            if entry.pages:
                cmd += ["--pages", str(entry.pages)]
            if entry.platforms:
                cmd += ["--platforms"] + list(entry.platforms)
            print(f"  候選人：{entry.candidate}")
            print(f"  排程：  {entry.schedule}")
            print(f"  逾時：  {entry.timeout_minutes} 分鐘")
            print(f"  指令：  {' '.join(cmd)}")
            print()
        return

    # 建立排程器（BackgroundScheduler + ThreadPoolExecutor）
    max_workers = max(len(config.runs), 4)
    scheduler = BackgroundScheduler(
        executors={"default": APSThreadPoolExecutor(max_workers=max_workers)},
        timezone=_TIMEZONE,
    )

    for entry in config.runs:
        _running[entry.candidate] = False  # 初始化重疊防護
        scheduler.add_job(
            _run_candidate,
            trigger=CronTrigger.from_crontab(entry.schedule, timezone=_TIMEZONE),
            args=[entry],
            id=entry.candidate,
            replace_existing=True,
        )
        print(f"  ✅ 已排程：{entry.candidate}  [{entry.schedule}]  逾時：{entry.timeout_minutes}m")

    scheduler.start()
    _setup_shutdown(scheduler)
    _print_startup_summary(scheduler, config.runs)

    # 維持主執行緒存活（BackgroundScheduler 在 daemon 執行緒中運作）
    try:
        while True:
            time.sleep(1)
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        if scheduler.running:
            scheduler.shutdown(wait=False)
        print("\n排程器已停止。")


if __name__ == "__main__":
    main()
