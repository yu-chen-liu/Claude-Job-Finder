from __future__ import annotations

"""Generate a self-contained HTML report from a saved run.

Usage (standalone):
    python -m tools.report                          # latest run
    python -m tools.report .tmp/runs/20260415_031851_數據分析.jsonl

Called from run.py automatically after each run:
    from tools.report import generate_report
    html_path = generate_report(jsonl_path)
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from html import escape

from tools.schemas import MatchedJob

# ── colour helpers ──────────────────────────────────────────────────────────

def _score_color(score: int) -> tuple[str, str]:
    """Return (bg_hex, text_hex) for a score badge."""
    if score >= 70:
        return "#16a34a", "#ffffff"   # green
    if score >= 50:
        return "#d97706", "#ffffff"   # amber
    return "#dc2626", "#ffffff"       # red


def _rec_badge(rec: str) -> str:
    colors = {
        "Apply":   ("#16a34a", "#fff"),
        "Consider":("#d97706", "#fff"),
        "Skip":    ("#6b7280", "#fff"),
    }
    bg, fg = colors.get(rec, ("#6b7280", "#fff"))
    return (
        f'<span style="background:{bg};color:{fg};padding:2px 10px;'
        f'border-radius:999px;font-size:0.78rem;font-weight:600;'
        f'letter-spacing:.04em">{escape(rec)}</span>'
    )


def _platform_badge(platform: str) -> str:
    colors = {
        "104":  "#2563eb",
        "cake": "#7c3aed",
        "1111": "#db2777",
        "ejob": "#0891b2",
    }
    bg = colors.get(platform, "#6b7280")
    return (
        f'<span style="background:{bg};color:#fff;padding:1px 8px;'
        f'border-radius:4px;font-size:0.72rem;font-weight:600">'
        f'{escape(platform)}</span>'
    )


def _salary_text(min_: int | None, max_: int | None, salary_fit: str) -> str:
    if min_ is not None and max_ is not None:
        if min_ == max_:
            return f"月薪 {min_:,}"
        return f"月薪 {min_:,}–{max_:,}"
    if min_ is not None:
        return f"月薪 {min_:,}+"
    if salary_fit == "Not Specified":
        return "薪資面議"
    return "—"


def _salary_fit_label(salary_fit: str, salary_text: str) -> str:
    if salary_fit == "Below Range":
        return f'<span style="color:#dc2626">⚠ {escape(salary_text)} (低於期望)</span>'
    if salary_fit == "In Range":
        return f'<span style="color:#16a34a">✓ {escape(salary_text)}</span>'
    return f'<span style="color:#6b7280">{escape(salary_text)}</span>'


# ── card builder ─────────────────────────────────────────────────────────────

def _build_card(mj: MatchedJob, idx: int) -> str:
    j, m = mj.job, mj.match
    job_url = str(j.url)          # HttpUrl → str for html.escape()
    score_bg, score_fg = _score_color(m.score)

    sal_text = _salary_text(j.salary_min, j.salary_max, m.salary_fit)
    sal_label = _salary_fit_label(m.salary_fit, sal_text)

    meta_parts = []
    if j.location:
        meta_parts.append(f"📍 {escape(j.location)}")
    meta_parts.append(sal_label)
    if j.experience:
        meta_parts.append(f"🗓 {escape(j.experience)}")
    if j.education:
        meta_parts.append(f"🎓 {escape(j.education)}")
    if j.posted_date:
        meta_parts.append(f"📅 {escape(str(j.posted_date))}")

    def _bullets(items: list[str], icon: str, color: str) -> str:
        if not items:
            return ""
        lis = "".join(
            f'<li style="margin-bottom:4px">{icon} {escape(it)}</li>'
            for it in items
        )
        return f'<ul style="margin:6px 0 0 0;padding-left:18px;color:{color};font-size:0.88rem">{lis}</ul>'

    matches_html = _bullets(m.key_matches, "✓", "#15803d")
    gaps_html    = _bullets(m.gaps,        "✗", "#b91c1c")

    tips_html = ""
    if m.resume_tips:
        tips_lis = "".join(
            f'<li style="margin-bottom:5px">{escape(t)}</li>'
            for t in m.resume_tips
        )
        tips_html = (
            f'<details style="margin-top:12px">'
            f'<summary style="cursor:pointer;font-size:0.85rem;color:#4b5563;'
            f'font-weight:600">💡 履歷建議 ({len(m.resume_tips)} 則)</summary>'
            f'<ul style="margin:8px 0 0 0;padding-left:20px;color:#374151;'
            f'font-size:0.84rem;line-height:1.6">{tips_lis}</ul>'
            f'</details>'
        )

    # Border colour by recommendation
    border_colors = {"Apply": "#16a34a", "Consider": "#d97706", "Skip": "#e5e7eb"}
    border = border_colors.get(m.recommendation, "#e5e7eb")

    return f"""
<div style="background:#fff;border:1.5px solid {border};border-radius:12px;
            padding:20px 24px;margin-bottom:18px;box-shadow:0 1px 4px rgba(0,0,0,.06)">
  <!-- header row -->
  <div style="display:flex;align-items:flex-start;gap:14px">
    <!-- score badge -->
    <div style="flex-shrink:0;background:{score_bg};color:{score_fg};
                width:52px;height:52px;border-radius:10px;display:flex;
                align-items:center;justify-content:center;
                font-size:1.4rem;font-weight:700;letter-spacing:-.5px">
      {m.score}
    </div>
    <!-- title block -->
    <div style="flex:1;min-width:0">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
        <a href="{escape(job_url)}" target="_blank" rel="noopener"
           style="font-size:1.08rem;font-weight:700;color:#111827;
                  text-decoration:none;word-break:break-word">
          {escape(j.title)}
        </a>
        {_platform_badge(j.platform)}
        {_rec_badge(m.recommendation)}
      </div>
      <div style="color:#4b5563;font-size:0.9rem;margin-top:3px">
        🏢 {escape(j.company)}
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:14px;margin-top:6px;
                  font-size:0.84rem;color:#6b7280">
        {"  &nbsp;·&nbsp;  ".join(meta_parts)}
      </div>
    </div>
  </div>
  <!-- verdict line -->
  <div style="margin-top:14px;font-size:0.88rem;color:#374151;
              background:#f9fafb;border-radius:8px;padding:10px 14px;
              border-left:3px solid {score_bg};line-height:1.6">
    <strong style="color:#1f2937">{escape(m.verdict)}</strong> — {escape(m.explanation)}
  </div>
  <!-- matches / gaps -->
  <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:12px">
    <div>
      <div style="font-size:0.8rem;font-weight:700;color:#15803d;
                  text-transform:uppercase;letter-spacing:.05em">命中</div>
      {matches_html or '<p style="font-size:.84rem;color:#9ca3af;margin:4px 0">—</p>'}
    </div>
    <div>
      <div style="font-size:0.8rem;font-weight:700;color:#b91c1c;
                  text-transform:uppercase;letter-spacing:.05em">落差</div>
      {gaps_html or '<p style="font-size:.84rem;color:#9ca3af;margin:4px 0">—</p>'}
    </div>
  </div>
  {tips_html}
  <!-- link -->
  <div style="margin-top:12px;text-align:right">
    <a href="{escape(job_url)}" target="_blank" rel="noopener"
       style="font-size:0.82rem;color:#2563eb;text-decoration:none">
      查看職缺 →
    </a>
  </div>
</div>"""


# ── full page ─────────────────────────────────────────────────────────────────

def _build_html(
    results: list[MatchedJob],
    meta: dict,
) -> str:
    keyword  = meta.get("keyword", "")
    ts_raw   = meta.get("ts", "")
    platforms = meta.get("platforms", [])
    total_cost = meta.get("total_cost_usd", 0)
    cache_hit  = meta.get("cache_hit_rate", 0)
    score_dist = meta.get("score_distribution", {})
    total_jobs = meta.get("total_jobs", len(results))

    # Parse timestamp
    try:
        dt = datetime.fromisoformat(ts_raw).astimezone()
        ts_display = dt.strftime("%Y/%m/%d %H:%M")
    except Exception:
        ts_display = ts_raw[:16] if ts_raw else "—"

    # Distribution bars
    apply_n   = score_dist.get("Apply", 0)
    consider_n= score_dist.get("Consider", 0)
    skip_n    = score_dist.get("Skip", 0)

    def _dist_bar(label: str, count: int, color: str, total: int) -> str:
        pct = round(count / total * 100) if total else 0
        return f"""
        <div style="display:flex;align-items:center;gap:10px;margin-bottom:6px">
          <div style="width:60px;text-align:right;font-size:.82rem;color:#6b7280">{label}</div>
          <div style="flex:1;background:#f3f4f6;border-radius:4px;height:14px;overflow:hidden">
            <div style="width:{pct}%;background:{color};height:100%;
                        transition:width .4s"></div>
          </div>
          <div style="width:28px;font-size:.82rem;font-weight:700;color:{color}">{count}</div>
        </div>"""

    dist_html = (
        _dist_bar("Apply",   apply_n,   "#16a34a", total_jobs) +
        _dist_bar("Consider",consider_n,"#d97706", total_jobs) +
        _dist_bar("Skip",    skip_n,    "#9ca3af", total_jobs)
    )

    platform_badges = " ".join(_platform_badge(p) for p in platforms)

    cards_html = "\n".join(_build_card(mj, i+1) for i, mj in enumerate(results))

    return f"""<!DOCTYPE html>
<html lang="zh-TW">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Job-Finder 報表 — {escape(keyword)} ({ts_display})</title>
<style>
  *, *::before, *::after {{ box-sizing: border-box }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans TC",
                 sans-serif;
    background: #f3f4f6;
    color: #111827;
    margin: 0;
    padding: 24px 16px;
  }}
  .container {{ max-width: 860px; margin: 0 auto }}
  details summary::-webkit-details-marker {{ display:none }}
  @media (max-width: 600px) {{
    .grid-2 {{ grid-template-columns: 1fr !important }}
  }}
</style>
</head>
<body>
<div class="container">

  <!-- ── Header ── -->
  <div style="background:#1e293b;color:#f8fafc;border-radius:14px;
              padding:24px 28px;margin-bottom:24px">
    <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap">
      <div style="font-size:1.6rem;font-weight:800;letter-spacing:-.5px">
        Job-Finder 媒合報表
      </div>
      <div style="flex:1"></div>
      <div style="font-size:.85rem;color:#94a3b8">{ts_display}</div>
    </div>
    <div style="margin-top:10px;display:flex;align-items:center;gap:10px;flex-wrap:wrap">
      <span style="font-size:1.1rem;font-weight:600">🔍 {escape(keyword)}</span>
      <span style="color:#64748b">·</span>
      {platform_badges}
    </div>

    <!-- stats row -->
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));
                gap:14px;margin-top:18px">
      <div style="background:#0f172a;border-radius:10px;padding:12px 14px">
        <div style="font-size:1.6rem;font-weight:700">{total_jobs}</div>
        <div style="font-size:.78rem;color:#94a3b8;margin-top:2px">媒合職缺</div>
      </div>
      <div style="background:#0f172a;border-radius:10px;padding:12px 14px">
        <div style="font-size:1.6rem;font-weight:700;color:#4ade80">{apply_n + consider_n}</div>
        <div style="font-size:.78rem;color:#94a3b8;margin-top:2px">值得考慮</div>
      </div>
      <div style="background:#0f172a;border-radius:10px;padding:12px 14px">
        <div style="font-size:1.6rem;font-weight:700;color:#fbbf24">
          {round(cache_hit*100)}%
        </div>
        <div style="font-size:.78rem;color:#94a3b8;margin-top:2px">快取命中率</div>
      </div>
      <div style="background:#0f172a;border-radius:10px;padding:12px 14px">
        <div style="font-size:1.6rem;font-weight:700;color:#67e8f9">
          ${total_cost:.4f}
        </div>
        <div style="font-size:.78rem;color:#94a3b8;margin-top:2px">API 費用</div>
      </div>
    </div>

    <!-- distribution -->
    <div style="background:#0f172a;border-radius:10px;padding:14px 18px;margin-top:14px">
      <div style="font-size:.78rem;color:#94a3b8;margin-bottom:10px;font-weight:600;
                  text-transform:uppercase;letter-spacing:.06em">分數分布</div>
      {dist_html}
    </div>
  </div>

  <!-- ── Job Cards ── -->
  {cards_html}

  <div style="text-align:center;color:#9ca3af;font-size:.78rem;margin-top:24px;
              padding-bottom:32px">
    由 Job-Finder 自動產生 · {ts_display}
  </div>
</div>
</body>
</html>"""


# ── public API ────────────────────────────────────────────────────────────────

def generate_report(jsonl_path: Path) -> Path:
    """Read *jsonl_path* + its .meta.json sidecar → write .html alongside.

    Returns the path of the generated HTML file.
    """
    jsonl_path = Path(jsonl_path)
    meta_path  = jsonl_path.with_suffix(".meta.json")

    # Load results
    results: list[MatchedJob] = []
    with jsonl_path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                results.append(MatchedJob.model_validate_json(line))

    # Load metadata (graceful fallback)
    meta: dict = {}
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))

    html = _build_html(results, meta)

    html_path = jsonl_path.with_suffix(".html")
    html_path.write_text(html, encoding="utf-8")
    return html_path


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    from tools.storage import RunStorage

    if len(sys.argv) >= 2:
        target = Path(sys.argv[1])
    else:
        storage = RunStorage()
        target = storage.latest_run()
        if not target:
            print("❌ 找不到任何執行紀錄，請先跑 run.py")
            sys.exit(1)
        print(f"使用最新執行紀錄：{target}")

    out = generate_report(target)
    print(f"✅ HTML 報表已產生：{out}")
