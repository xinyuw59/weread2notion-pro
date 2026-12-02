"""
Builds a GitHub-contributions-style reading heatmap SVG straight from
WeChat Reading's own daily-reading-time endpoint, using nothing but the
WEREAD_COOKIE - no third-party relay service involved.

(The `github-heatmap` package this workflow used to call for this has,
as of its newer releases, moved to a proprietary token service at
api.notionhub.app and dropped its --weread_cookie flag entirely, which is
why the old "weread heatmap" step started failing. This script replaces
that step.)

Writes to OUT_FOLDER/<OUTPUT_FILENAME>, overwriting in place every run so
the file name - and therefore the URL already embedded in the Notion page
- never changes.

Required environment variable:
  WEREAD_COOKIE
Optional:
  YEAR               - a single year, e.g. "2026" (default: current year)
  OUTPUT_FILENAME     - svg filename inside OUT_FOLDER (default: keeps the
                        existing file already embedded in Notion)
"""

import calendar
import os
from datetime import date, datetime, timedelta, timezone

from weread_api import WeReadApi

OUT_FOLDER = "OUT_FOLDER"
DEFAULT_OUTPUT_FILENAME = "44fe7d11-56c2-4c40-8702-9136bcb11e49.svg"

BACKGROUND_COLOR = "#FFFFFF"
DOM_COLOR = "#EBEDF0"  # no reading that day
TRACK_COLOR = "#ACE7AE"  # some reading
SPECIAL_COLOR1 = "#69C16E"  # more reading
SPECIAL_COLOR2 = "#549F57"  # most reading
TEXT_COLOR = "#000000"

CELL = 11
GUTTER = 3
LEFT_MARGIN = 28
TOP_MARGIN = 20


def get_daily_minutes(weread_api):
    """{date(): minutes_read} built from WeRead's readdata/summary endpoint."""
    weread_api.session.get("https://weread.qq.com/")
    api_data = weread_api.get_api_data()
    print(f"[debug] api_data 顶层字段: {list(api_data.keys())}")
    if "errcode" in api_data:
        print(f"[debug] errcode={api_data.get('errcode')} errmsg={api_data.get('errmsg')}")
    read_times = api_data.get("readTimes", {}) or {}
    print(f"[debug] readTimes 条目数: {len(read_times)}")
    if read_times:
        sample = list(read_times.items())[:5]
        print(f"[debug] readTimes 样例 (时间戳: 秒数): {sample}")
    daily_minutes = {}
    for ts_str, seconds in read_times.items():
        d = datetime.fromtimestamp(int(ts_str), tz=timezone.utc).date()
        daily_minutes[d] = round((seconds or 0) / 60.0, 1)
    if daily_minutes:
        print(f"[debug] 解析出的天数: {len(daily_minutes)}, 年份范围: "
              f"{min(daily_minutes).isoformat()} ~ {max(daily_minutes).isoformat()}")
    return daily_minutes


def color_for(minutes):
    if not minutes:
        return DOM_COLOR
    if minutes < 15:
        return TRACK_COLOR
    if minutes < 45:
        return SPECIAL_COLOR1
    return SPECIAL_COLOR2


def build_svg(daily_minutes, year):
    start = date(year, 1, 1)
    end = date(year, 12, 31)
    # Align the grid to start on a Sunday, like GitHub's graph.
    grid_start = start - timedelta(days=(start.weekday() + 1) % 7)

    weeks = []
    cursor = grid_start
    while cursor <= end:
        week = [cursor + timedelta(days=i) for i in range(7)]
        weeks.append(week)
        cursor += timedelta(days=7)

    width = LEFT_MARGIN + len(weeks) * (CELL + GUTTER) + GUTTER
    height = TOP_MARGIN + 7 * (CELL + GUTTER) + 30

    total_minutes = sum(
        m for d, m in daily_minutes.items() if d.year == year
    )
    active_days = sum(1 for d, m in daily_minutes.items() if d.year == year and m > 0)

    svg_parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        f'<rect width="100%" height="100%" fill="{BACKGROUND_COLOR}"/>',
    ]

    month_labels_drawn = set()
    for week_idx, week in enumerate(weeks):
        x = LEFT_MARGIN + week_idx * (CELL + GUTTER)
        first_of_week = week[0]
        if first_of_week.day <= 7 and first_of_week.year == year:
            month_key = (first_of_week.year, first_of_week.month)
            if month_key not in month_labels_drawn:
                month_labels_drawn.add(month_key)
                month_name = calendar.month_abbr[first_of_week.month]
                svg_parts.append(
                    f'<text x="{x}" y="{TOP_MARGIN - 6}" font-size="9" '
                    f'fill="{TEXT_COLOR}" font-family="sans-serif">{month_name}</text>'
                )
        for day_idx, day in enumerate(week):
            y = TOP_MARGIN + day_idx * (CELL + GUTTER)
            if day.year != year:
                continue
            minutes = daily_minutes.get(day, 0)
            fill = color_for(minutes)
            svg_parts.append(
                f'<rect x="{x}" y="{y}" width="{CELL}" height="{CELL}" rx="2" ry="2" '
                f'fill="{fill}"><title>{day.isoformat()}: {minutes:.0f} 分钟</title></rect>'
            )

    footer_y = height - 10
    hours = int(total_minutes // 60)
    mins = int(total_minutes % 60)
    svg_parts.append(
        f'<text x="{LEFT_MARGIN}" y="{footer_y}" font-size="11" fill="{TEXT_COLOR}" '
        f'font-family="sans-serif">{year} 年微信读书：共读 {hours} 时 {mins} 分，'
        f'{active_days} 天有阅读记录</text>'
    )
    svg_parts.append("</svg>")
    return "\n".join(svg_parts)


if __name__ == "__main__":
    year = int(os.getenv("YEAR") or datetime.now().year)
    output_filename = os.getenv("OUTPUT_FILENAME") or DEFAULT_OUTPUT_FILENAME

    weread_api = WeReadApi()
    daily_minutes = get_daily_minutes(weread_api)
    svg = build_svg(daily_minutes, year)

    os.makedirs(OUT_FOLDER, exist_ok=True)
    out_path = os.path.join(OUT_FOLDER, output_filename)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(svg)
    print(f"热力图已写入 {out_path}")
