"""
Report generation.

Outputs:
  {output_dir}/top10_all_jobs.json
  {output_dir}/job_{job_id}_top10.json
  {output_dir}/top10_report.html
"""
from __future__ import annotations

import html
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------ #
# JSON reports                                                          #
# ------------------------------------------------------------------ #

def write_json_reports(all_rankings: list[dict], output_dir: str) -> None:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    combined: list[dict] = []
    for ranking in all_rankings:
        job_id = ranking["job_id"]
        job_title = ranking["job_title"]
        top10 = json.loads(ranking["top10_json"]) if isinstance(ranking["top10_json"], str) else ranking["top10_json"]

        job_report = {"job_id": job_id, "job_title": job_title, "top10": top10}
        combined.append(job_report)

        per_job_path = out / f"job_{job_id}_top10.json"
        per_job_path.write_text(json.dumps(job_report, indent=2), encoding="utf-8")
        logger.info("Wrote %s", per_job_path)

    all_path = out / "top10_all_jobs.json"
    all_path.write_text(json.dumps(combined, indent=2), encoding="utf-8")
    logger.info("Wrote %s", all_path)


# ------------------------------------------------------------------ #
# HTML report                                                           #
# ------------------------------------------------------------------ #

_HTML_TEMPLATE = """\
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <title>BambooHR Candidate Rankings</title>
  <style>
    *, *::before, *::after {{ box-sizing: border-box; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #f5f7fa;
      color: #333;
      margin: 0;
      padding: 24px;
    }}
    h1 {{ color: #1a1a2e; margin-bottom: 4px; }}
    .generated {{ color: #888; font-size: 0.85em; margin-bottom: 32px; }}
    .job-section {{
      background: #fff;
      border-radius: 8px;
      box-shadow: 0 1px 4px rgba(0,0,0,.12);
      margin-bottom: 32px;
      overflow: hidden;
    }}
    .job-header {{
      background: #1a1a2e;
      color: #fff;
      padding: 14px 20px;
    }}
    .job-header h2 {{ margin: 0; font-size: 1.1em; }}
    .job-header span {{ opacity: .65; font-size: 0.85em; }}
    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.88em;
    }}
    th {{
      background: #f0f2f5;
      text-align: left;
      padding: 10px 14px;
      font-weight: 600;
      border-bottom: 2px solid #e0e4ea;
    }}
    td {{
      padding: 10px 14px;
      border-bottom: 1px solid #eee;
      vertical-align: top;
    }}
    tr:last-child td {{ border-bottom: none; }}
    tr:hover td {{ background: #fafbfc; }}
    .rank {{ font-weight: 700; color: #555; text-align: center; }}
    .score {{
      font-weight: 700;
      font-size: 1.05em;
    }}
    .score-high   {{ color: #16a34a; }}
    .score-mid    {{ color: #ca8a04; }}
    .score-low    {{ color: #dc2626; }}
    .rec-strong {{ background: #dcfce7; color: #166534; padding: 2px 8px; border-radius: 4px; }}
    .rec-yes    {{ background: #dbeafe; color: #1e40af; padding: 2px 8px; border-radius: 4px; }}
    .rec-maybe  {{ background: #fef9c3; color: #854d0e; padding: 2px 8px; border-radius: 4px; }}
    .rec-no     {{ background: #fee2e2; color: #991b1b; padding: 2px 8px; border-radius: 4px; }}
    .tags {{ display: flex; flex-wrap: wrap; gap: 4px; }}
    .tag {{
      background: #e0e7ef;
      border-radius: 3px;
      padding: 1px 6px;
      font-size: 0.8em;
    }}
    .tag-gap {{ background: #fee2e2; }}
    .summary-cell {{ max-width: 260px; }}
    .no-data {{ padding: 20px; color: #888; font-style: italic; }}
  </style>
</head>
<body>
  <h1>BambooHR Candidate Rankings</h1>
  <p class="generated">Generated: {generated_at}</p>
  {job_sections}
</body>
</html>
"""

_JOB_SECTION = """\
<div class="job-section">
  <div class="job-header">
    <h2>{job_title}</h2>
    <span>Job ID: {job_id}</span>
  </div>
  {table_or_empty}
</div>
"""

_TABLE = """\
<table>
  <thead>
    <tr>
      <th>Rank</th>
      <th>Candidate</th>
      <th>Score</th>
      <th>Yrs Relevant</th>
      <th>Recommendation</th>
      <th>Strengths</th>
      <th>Gaps</th>
      <th>Summary</th>
    </tr>
  </thead>
  <tbody>
    {rows}
  </tbody>
</table>
"""


def _rec_class(rec: str) -> str:
    return {
        "Strong Yes": "rec-strong",
        "Yes": "rec-yes",
        "Maybe": "rec-maybe",
        "No": "rec-no",
    }.get(rec, "rec-maybe")


def _score_class(score: int) -> str:
    if score >= 75:
        return "score-high"
    if score >= 50:
        return "score-mid"
    return "score-low"


def _tags(items: list[str], css_extra: str = "") -> str:
    if not items:
        return "<em style='color:#bbb'>—</em>"
    cls = f"tag {css_extra}".strip()
    return '<div class="tags">' + "".join(
        f'<span class="{cls}">{html.escape(t)}</span>' for t in items
    ) + "</div>"


def _candidate_name(row: dict) -> str:
    first = html.escape(row.get("candidate_first") or "")
    last = html.escape(row.get("candidate_last") or "")
    name = f"{first} {last}".strip()
    return name or "<em>Unknown</em>"


def write_html_report(all_rankings: list[dict], output_dir: str) -> None:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    job_sections_html: list[str] = []

    for ranking in all_rankings:
        job_id = ranking["job_id"]
        job_title = html.escape(ranking.get("job_title") or str(job_id))
        top10 = json.loads(ranking["top10_json"]) if isinstance(ranking["top10_json"], str) else ranking["top10_json"]

        if not top10:
            table_or_empty = '<p class="no-data">No candidates scored for this job.</p>'
        else:
            rows_html: list[str] = []
            for rank, row in enumerate(top10, 1):
                score = int(row.get("score") or 0)
                strengths = _parse_json_list(row.get("strengths"))
                gaps = _parse_json_list(row.get("gaps"))
                rec = row.get("recommendation") or "No"
                rows_html.append(
                    f"<tr>"
                    f'<td class="rank">{rank}</td>'
                    f"<td>{_candidate_name(row)}</td>"
                    f'<td class="score {_score_class(score)}">{score}</td>'
                    f"<td>{float(row.get('years_relevant') or 0):.1f}</td>"
                    f'<td><span class="{_rec_class(rec)}">{html.escape(rec)}</span></td>'
                    f"<td>{_tags(strengths)}</td>"
                    f"<td>{_tags(gaps, 'tag-gap')}</td>"
                    f'<td class="summary-cell">{html.escape(row.get("summary") or "")}</td>'
                    f"</tr>"
                )
            table_or_empty = _TABLE.format(rows="\n".join(rows_html))

        job_sections_html.append(
            _JOB_SECTION.format(
                job_title=job_title,
                job_id=html.escape(str(job_id)),
                table_or_empty=table_or_empty,
            )
        )

    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    final_html = _HTML_TEMPLATE.format(
        generated_at=html.escape(generated_at),
        job_sections="".join(job_sections_html) or "<p>No rankings generated.</p>",
    )

    report_path = out / "top10_report.html"
    report_path.write_text(final_html, encoding="utf-8")
    logger.info("Wrote HTML report: %s", report_path)


# ------------------------------------------------------------------ #
# Helpers                                                               #
# ------------------------------------------------------------------ #

def _parse_json_list(val: Any) -> list[str]:
    if isinstance(val, list):
        return [str(v) for v in val]
    if isinstance(val, str):
        try:
            parsed = json.loads(val)
            if isinstance(parsed, list):
                return [str(v) for v in parsed]
        except (json.JSONDecodeError, ValueError):
            return [val] if val else []
    return []
