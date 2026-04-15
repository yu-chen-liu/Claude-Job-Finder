from __future__ import annotations

"""Email notifier for Job-Finder run results.

Reads GMAIL_SENDER, GMAIL_APP_PASSWORD, NOTIFY_EMAIL from environment.
Sends an HTML summary email with the top jobs (Apply / Consider).

Usage:
    from tools.notifier import send_run_notification
    send_run_notification(results, meta, html_path)
"""

import logging
import os
import smtplib
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape
from pathlib import Path

from tools.schemas import MatchedJob

logger = logging.getLogger(__name__)

# ── colour helpers (same palette as report.py) ───────────────────────────────

def _score_bg(score: int) -> str:
    if score >= 70:
        return "#16a34a"
    if score >= 50:
        return "#d97706"
    return "#dc2626"


def _rec_style(rec: str) -> tuple[str, str]:
    """Return (bg, fg) for recommendation badge."""
    return {
        "Apply":   ("#16a34a", "#fff"),
        "Consider":("#d97706", "#fff"),
        "Skip":    ("#6b7280", "#fff"),
    }.get(rec, ("#6b7280", "#fff"))


# ── email HTML builder ────────────────────────────────────────────────────────

def _build_job_row(mj: MatchedJob) -> str:
    j, m = mj.job, mj.match
    score_bg = _score_bg(m.score)
    rec_bg, rec_fg = _rec_style(m.recommendation)

    sal_parts = []
    if j.salary_min and j.salary_max:
        sal_parts.append(f"月薪 {j.salary_min:,}–{j.salary_max:,}")
    elif j.salary_min:
        sal_parts.append(f"月薪 {j.salary_min:,}+")
    else:
        sal_parts.append("薪資面議")

    meta = f"📍 {escape(j.location or '—')}　{sal_parts[0]}"
    if j.experience:
        meta += f"　{escape(j.experience)}"

    top_matches = "".join(
        f'<li style="margin:2px 0;font-size:13px;color:#15803d">✓ {escape(it)}</li>'
        for it in m.key_matches[:3]
    )
    top_gaps = "".join(
        f'<li style="margin:2px 0;font-size:13px;color:#b91c1c">✗ {escape(it)}</li>'
        for it in m.gaps[:2]
    )

    return f"""
<tr>
  <td style="padding:16px 20px;border-bottom:1px solid #f3f4f6;vertical-align:top">
    <!-- score + title row -->
    <table width="100%" cellpadding="0" cellspacing="0" border="0">
      <tr>
        <td style="width:52px;vertical-align:top">
          <div style="background:{score_bg};color:#fff;width:46px;height:46px;
                      border-radius:10px;text-align:center;line-height:46px;
                      font-size:18px;font-weight:700">{m.score}</div>
        </td>
        <td style="padding-left:12px;vertical-align:top">
          <div style="margin-bottom:4px">
            <a href="{escape(str(j.url))}" style="font-size:15px;font-weight:700;
               color:#111827;text-decoration:none">{escape(j.title)}</a>
            &nbsp;
            <span style="background:{rec_bg};color:{rec_fg};font-size:11px;
                         font-weight:600;padding:2px 8px;border-radius:999px">
              {escape(m.recommendation)}
            </span>
          </div>
          <div style="font-size:13px;color:#4b5563;margin-bottom:3px">
            🏢 {escape(j.company)}
          </div>
          <div style="font-size:12px;color:#6b7280">{meta}</div>
        </td>
      </tr>
    </table>
    <!-- explanation -->
    <div style="margin-top:10px;font-size:13px;color:#374151;
                background:#f9fafb;border-left:3px solid {score_bg};
                border-radius:4px;padding:8px 12px;line-height:1.55">
      {escape(m.explanation)}
    </div>
    <!-- matches / gaps -->
    <table width="100%" cellpadding="0" cellspacing="0" border="0"
           style="margin-top:8px">
      <tr>
        <td width="50%" style="vertical-align:top;padding-right:8px">
          <div style="font-size:11px;font-weight:700;color:#15803d;
                      text-transform:uppercase;letter-spacing:.05em;
                      margin-bottom:4px">命中</div>
          <ul style="margin:0;padding-left:16px">{top_matches or '<li style="font-size:13px;color:#9ca3af">—</li>'}</ul>
        </td>
        <td width="50%" style="vertical-align:top;padding-left:8px">
          <div style="font-size:11px;font-weight:700;color:#b91c1c;
                      text-transform:uppercase;letter-spacing:.05em;
                      margin-bottom:4px">落差</div>
          <ul style="margin:0;padding-left:16px">{top_gaps or '<li style="font-size:13px;color:#9ca3af">—</li>'}</ul>
        </td>
      </tr>
    </table>
    <!-- link -->
    <div style="text-align:right;margin-top:8px">
      <a href="{escape(str(j.url))}" style="font-size:12px;color:#2563eb">
        查看職缺 →
      </a>
    </div>
  </td>
</tr>"""


def _build_email_html(
    results: list[MatchedJob],
    meta: dict,
    html_report_path: Path | None = None,
) -> str:
    keyword   = meta.get("keyword", "—")
    ts_raw    = meta.get("ts", "")
    platforms = meta.get("platforms", [])
    total_jobs  = meta.get("total_jobs", len(results))
    total_cost  = meta.get("total_cost_usd", 0.0)
    cache_hit   = meta.get("cache_hit_rate", 0.0)
    score_dist  = meta.get("score_distribution", {})

    try:
        dt = datetime.fromisoformat(ts_raw).astimezone()
        ts_display = dt.strftime("%Y/%m/%d %H:%M")
    except Exception:
        ts_display = ts_raw[:16] if ts_raw else "—"

    apply_n   = score_dist.get("Apply", 0)
    consider_n= score_dist.get("Consider", 0)
    skip_n    = score_dist.get("Skip", 0)
    notable   = apply_n + consider_n

    platform_str = " / ".join(platforms) if platforms else "—"

    # Email only shows high-fit jobs (score >= 70); full details are in the HTML report
    highlight = [r for r in results if r.match.score >= 70]
    job_rows = "".join(_build_job_row(mj) for mj in highlight)

    if not highlight:
        job_rows = """
<tr><td style="padding:32px 20px;text-align:center;color:#9ca3af;font-size:14px">
  本次沒有分數 ≥ 70 的高度符合職缺。
</td></tr>"""

    return f"""<!DOCTYPE html>
<html lang="zh-TW">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:#f3f4f6;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans TC',sans-serif">
<table width="100%" cellpadding="0" cellspacing="0" border="0"
       style="background:#f3f4f6;padding:24px 12px">
  <tr><td align="center">
    <table width="600" cellpadding="0" cellspacing="0" border="0"
           style="max-width:600px;width:100%">

      <!-- ── Header ── -->
      <tr>
        <td style="background:#1e293b;border-radius:14px 14px 0 0;
                   padding:24px 28px;color:#f8fafc">
          <div style="font-size:22px;font-weight:800;letter-spacing:-.5px">
            Job-Finder 媒合報告
          </div>
          <div style="font-size:13px;color:#94a3b8;margin-top:4px">
            {ts_display}　·　🔍 {escape(keyword)}　·　{escape(platform_str)}
          </div>
        </td>
      </tr>

      <!-- ── Stats row ── -->
      <tr>
        <td style="background:#0f172a;padding:16px 28px">
          <table width="100%" cellpadding="0" cellspacing="0" border="0">
            <tr>
              <td align="center" style="width:25%;padding:8px 0">
                <div style="font-size:28px;font-weight:700;color:#f8fafc">{total_jobs}</div>
                <div style="font-size:11px;color:#94a3b8;margin-top:2px">媒合職缺</div>
              </td>
              <td align="center" style="width:25%;padding:8px 0;
                  border-left:1px solid #1e293b">
                <div style="font-size:28px;font-weight:700;color:#4ade80">{notable}</div>
                <div style="font-size:11px;color:#94a3b8;margin-top:2px">值得考慮</div>
              </td>
              <td align="center" style="width:25%;padding:8px 0;
                  border-left:1px solid #1e293b">
                <div style="font-size:28px;font-weight:700;color:#fbbf24">
                  {round(cache_hit * 100)}%
                </div>
                <div style="font-size:11px;color:#94a3b8;margin-top:2px">快取命中率</div>
              </td>
              <td align="center" style="width:25%;padding:8px 0;
                  border-left:1px solid #1e293b">
                <div style="font-size:28px;font-weight:700;color:#67e8f9">
                  ${total_cost:.4f}
                </div>
                <div style="font-size:11px;color:#94a3b8;margin-top:2px">API 費用</div>
              </td>
            </tr>
          </table>
        </td>
      </tr>

      <!-- ── Distribution mini-bar ── -->
      <tr>
        <td style="background:#1e293b;padding:12px 28px 20px">
          <table width="100%" cellpadding="0" cellspacing="0" border="0">
            <tr>
              <td style="font-size:11px;color:#94a3b8;padding-bottom:6px;
                         text-transform:uppercase;letter-spacing:.06em;font-weight:600"
                  colspan="3">分數分布</td>
            </tr>
            {"".join(f'''
            <tr>
              <td style="width:64px;font-size:12px;color:#94a3b8;text-align:right;
                         padding-right:8px;padding-bottom:5px">{lbl}</td>
              <td style="padding-right:8px;padding-bottom:5px">
                <table width="100%" cellpadding="0" cellspacing="0" border="0">
                  <tr>
                    <td style="background:#0f172a;border-radius:3px;height:12px;overflow:hidden">
                      <div style="width:{round(cnt/total_jobs*100) if total_jobs else 0}%;
                                  background:{color};height:12px"></div>
                    </td>
                  </tr>
                </table>
              </td>
              <td style="width:24px;font-size:12px;font-weight:700;color:{color};
                         padding-bottom:5px">{cnt}</td>
            </tr>''' for lbl, cnt, color in [
                ("Apply",   apply_n,   "#16a34a"),
                ("Consider",consider_n,"#d97706"),
                ("Skip",    skip_n,    "#9ca3af"),
            ])}
          </table>
        </td>
      </tr>

      <!-- ── Section title ── -->
      <tr>
        <td style="background:#fff;padding:18px 20px 4px;
                   font-size:13px;font-weight:700;color:#6b7280;
                   text-transform:uppercase;letter-spacing:.06em">
          高度符合（分數 ≥ 70）·　{len(highlight)} 筆
        </td>
      </tr>

      <!-- ── Job cards ── -->
      <tr>
        <td style="background:#fff">
          <table width="100%" cellpadding="0" cellspacing="0" border="0">
            {job_rows}
          </table>
        </td>
      </tr>

      <!-- ── Report link ── -->
      {"" if not html_report_path or not Path(html_report_path).exists() else f'''
      <tr>
        <td style="background:#fff;padding:4px 20px 18px;text-align:center">
          <a href="{Path(html_report_path).resolve().as_uri()}"
             style="display:inline-block;background:#2563eb;color:#fff;
                    font-size:13px;font-weight:600;padding:10px 28px;
                    border-radius:8px;text-decoration:none">
            查看完整分析報表 →
          </a>
          <div style="margin-top:8px;font-size:11px;color:#9ca3af;
                      word-break:break-all">{escape(str(html_report_path))}</div>
        </td>
      </tr>'''}

      <!-- ── Footer ── -->
      <tr>
        <td style="background:#f9fafb;border-radius:0 0 14px 14px;
                   padding:16px 20px;text-align:center;
                   font-size:11px;color:#9ca3af;border-top:1px solid #e5e7eb">
          由 Job-Finder 自動產生 · {ts_display}
        </td>
      </tr>

    </table>
  </td></tr>
</table>
</body>
</html>"""


# ── public API ────────────────────────────────────────────────────────────────

class NotifierConfig:
    """Read email config from environment variables.

    Args:
        recipient_override: If provided, use this address instead of NOTIFY_EMAIL.
                            The sender always comes from GMAIL_SENDER in .env.
    """

    def __init__(self, recipient_override: str | None = None) -> None:
        self.sender    = os.environ.get("GMAIL_SENDER", "")
        self.password  = os.environ.get("GMAIL_APP_PASSWORD", "")
        self.recipient = recipient_override or os.environ.get("NOTIFY_EMAIL", "")

    @property
    def ready(self) -> bool:
        return bool(self.sender and self.password and self.recipient)

    def missing(self) -> list[str]:
        fields: dict[str, str] = {
            "GMAIL_SENDER":       self.sender,
            "GMAIL_APP_PASSWORD": self.password,
            "NOTIFY_EMAIL":       self.recipient,
        }
        return [k for k, v in fields.items() if not v]


def send_run_notification(
    results: list[MatchedJob],
    meta: dict,
    html_report_path: Path | None = None,
    recipient_override: str | None = None,
) -> bool:
    """Build and send the daily run email.

    Args:
        recipient_override: Send to this address instead of NOTIFY_EMAIL.
                            Useful for per-candidate email settings in criteria.yaml.

    Returns True on success, False if skipped (config missing) or on error.
    """
    cfg = NotifierConfig(recipient_override=recipient_override)
    if not cfg.ready:
        missing = cfg.missing()
        logger.warning(
            "Email 通知已跳過：以下環境變數未設定：%s", ", ".join(missing)
        )
        return False

    keyword    = meta.get("keyword", "—")
    score_dist = meta.get("score_distribution", {})
    apply_n    = score_dist.get("Apply", 0)
    consider_n = score_dist.get("Consider", 0)
    notable    = apply_n + consider_n

    ts_raw = meta.get("ts", "")
    try:
        dt = datetime.fromisoformat(ts_raw).astimezone()
        ts_display = dt.strftime("%Y/%m/%d")
    except Exception:
        ts_display = ts_raw[:10] if ts_raw else "—"

    subject = (
        f"[Job-Finder] {keyword} 媒合報告 · {ts_display}"
        f" · {notable} 筆值得考慮"
    )

    # Build email
    msg = MIMEMultipart("related")
    msg["Subject"] = subject
    msg["From"]    = cfg.sender
    msg["To"]      = cfg.recipient

    html_body = _build_email_html(results, meta, html_report_path)
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    # Attach full HTML report
    if html_report_path and Path(html_report_path).exists():
        report_bytes = Path(html_report_path).read_bytes()
        attachment = MIMEText(report_bytes.decode("utf-8"), "html", "utf-8")
        attachment.add_header(
            "Content-Disposition",
            "attachment",
            filename=Path(html_report_path).name,
        )
        msg.attach(attachment)

    # Send via Gmail SMTP TLS
    try:
        with smtplib.SMTP("smtp.gmail.com", 587) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.login(cfg.sender, cfg.password)
            smtp.sendmail(cfg.sender, cfg.recipient, msg.as_string())
        logger.info("✅ 通知信已寄出 → %s｜主旨：%s", cfg.recipient, subject)
        return True
    except smtplib.SMTPAuthenticationError:
        logger.error(
            "❌ Gmail 驗證失敗。請確認 GMAIL_SENDER / GMAIL_APP_PASSWORD 正確，"
            "且已啟用 App Password（非帳號密碼）。"
        )
    except smtplib.SMTPException as e:
        logger.error("❌ 寄信失敗：%s", e)
    except OSError as e:
        logger.error("❌ 網路連線失敗：%s", e)
    return False


def send_error_notification(
    candidate: str,
    status: str,
    exit_code: int,
    duration_sec: float,
    cmd: list[str],
    recipient_override: str | None = None,
) -> bool:
    """Send a scheduler failure alert email.

    Args:
        candidate:         Candidate name (profile subfolder).
        status:            "failed" | "timeout" | "skipped"
        exit_code:         Subprocess return code; -1 if killed on timeout.
        duration_sec:      Wall-clock seconds from launch to termination.
        cmd:               The full subprocess command that was run.
        recipient_override: Send to this address instead of NOTIFY_EMAIL.

    Returns True on success, False if skipped or on SMTP error.
    """
    cfg = NotifierConfig(recipient_override=recipient_override)
    if not cfg.ready:
        logger.warning("錯誤通知已跳過（Email 未設定）：%s %s", candidate, status)
        return False

    ts_display = datetime.now(timezone.utc).astimezone().strftime("%Y/%m/%d %H:%M")
    subject = f"[Job-Finder] ⚠️ 排程執行失敗 - {candidate}"

    status_label = {"failed": "執行失敗", "timeout": "逾時終止", "skipped": "跳過（重疊）"}.get(
        status, status
    )
    status_color = "#dc2626"
    cmd_str = escape(" ".join(cmd))

    html_body = f"""<!DOCTYPE html>
<html lang="zh-TW">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:24px;background:#f3f4f6;
             font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans TC',sans-serif">
  <table width="600" cellpadding="0" cellspacing="0" border="0"
         style="max-width:600px;background:#fff;border-radius:12px;
                overflow:hidden;box-shadow:0 1px 3px rgba(0,0,0,.1)">
    <tr>
      <td style="background:#7f1d1d;padding:20px 24px;color:#fff">
        <div style="font-size:20px;font-weight:700">⚠️ 排程執行失敗</div>
        <div style="font-size:13px;color:#fca5a5;margin-top:4px">{ts_display}</div>
      </td>
    </tr>
    <tr>
      <td style="padding:24px">
        <table width="100%" cellpadding="8" cellspacing="0" border="0"
               style="border-collapse:collapse;font-size:14px">
          <tr style="border-bottom:1px solid #f3f4f6">
            <td style="color:#6b7280;width:100px">候選人</td>
            <td style="font-weight:600">{escape(candidate)}</td>
          </tr>
          <tr style="border-bottom:1px solid #f3f4f6">
            <td style="color:#6b7280">狀態</td>
            <td style="color:{status_color};font-weight:700">{escape(status_label)}</td>
          </tr>
          <tr style="border-bottom:1px solid #f3f4f6">
            <td style="color:#6b7280">結束碼</td>
            <td style="font-family:monospace">{exit_code}</td>
          </tr>
          <tr style="border-bottom:1px solid #f3f4f6">
            <td style="color:#6b7280">執行時間</td>
            <td>{round(duration_sec, 1)} 秒</td>
          </tr>
          <tr>
            <td style="color:#6b7280;vertical-align:top;padding-top:12px">指令</td>
            <td style="font-family:monospace;font-size:12px;
                       background:#f9fafb;padding:8px;border-radius:4px;
                       word-break:break-all">{cmd_str}</td>
          </tr>
        </table>
      </td>
    </tr>
    <tr>
      <td style="background:#f9fafb;padding:12px 24px;
                 font-size:11px;color:#9ca3af;border-top:1px solid #e5e7eb">
        由 Job-Finder Scheduler 自動產生 · {ts_display}
      </td>
    </tr>
  </table>
</body>
</html>"""

    msg = MIMEMultipart("related")
    msg["Subject"] = subject
    msg["From"] = cfg.sender
    msg["To"] = cfg.recipient
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    try:
        with smtplib.SMTP("smtp.gmail.com", 587) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.login(cfg.sender, cfg.password)
            smtp.sendmail(cfg.sender, cfg.recipient, msg.as_string())
        logger.info("⚠️ 錯誤通知已寄出 → %s｜%s %s", cfg.recipient, candidate, status)
        return True
    except smtplib.SMTPAuthenticationError:
        logger.error("❌ Gmail 驗證失敗（錯誤通知）")
    except smtplib.SMTPException as e:
        logger.error("❌ 錯誤通知寄信失敗：%s", e)
    except OSError as e:
        logger.error("❌ 錯誤通知網路失敗：%s", e)
    return False
