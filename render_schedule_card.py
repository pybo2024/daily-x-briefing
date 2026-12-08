"""Render a 16:9 (1600x900) US stock schedule / weekly preview PNG card using Playwright."""

from __future__ import annotations

import argparse
import html
import json
import re
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<style>
  * {{
    box-sizing: border-box;
    margin: 0;
    padding: 0;
  }}
  html, body {{
    width: 1600px;
    height: 900px;
    overflow: hidden;
    background: #0E1D1B;
    font-family: "Noto Sans CJK SC", "PingFang SC", "Microsoft YaHei", sans-serif;
    color: #F5F2EB;
    -webkit-font-smoothing: antialiased;
  }}
  .canvas {{
    width: 1600px;
    height: 900px;
    padding: 40px 64px 36px 64px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
  }}
  .top-bar {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding-bottom: 18px;
    border-bottom: 1.5px solid #1F3632;
  }}
  .badge {{
    display: inline-flex;
    align-items: center;
    background: #D9AE5B;
    color: #0E1D1B;
    font-size: 20px;
    font-weight: 800;
    letter-spacing: 0.5px;
    padding: 10px 22px;
    border-radius: 8px;
  }}
  .date-range {{
    font-size: 21px;
    font-weight: 600;
    color: #94ACA6;
    letter-spacing: 0.3px;
  }}
  .hero {{
    margin-top: 22px;
    margin-bottom: 22px;
  }}
  .headline {{
    font-size: 46px;
    font-weight: 900;
    line-height: 1.22;
    color: #F5F2EB;
    letter-spacing: -0.5px;
  }}
  .headline .accent {{
    color: #E6BC65;
  }}
  .subtitle {{
    margin-top: 10px;
    font-size: 21px;
    font-weight: 500;
    color: #94ACA6;
    line-height: 1.35;
  }}
  .rows {{
    flex: 1;
    display: flex;
    flex-direction: column;
    justify-content: center;
    gap: {row_gap}px;
  }}
  .row {{
    display: flex;
    align-items: center;
    background: #142926;
    border: 1.5px solid #23403B;
    border-radius: 14px;
    padding: {row_pad_y}px 32px;
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.22);
  }}
  .row.highlight {{
    background: #212B1E;
    border-color: #C49B46;
  }}
  .col-time {{
    width: 245px;
    flex-shrink: 0;
  }}
  .time-day {{
    font-size: 16px;
    font-weight: 700;
    color: #6EE7B7;
    margin-bottom: 4px;
  }}
  .row.highlight .time-day {{
    color: #E6BC65;
  }}
  .time-main {{
    font-size: {time_size}px;
    font-weight: 900;
    color: #F5F2EB;
    line-height: 1.15;
    letter-spacing: -0.3px;
  }}
  .dot-wrap {{
    width: 44px;
    flex-shrink: 0;
    display: flex;
    align-items: center;
    justify-content: center;
  }}
  .dot {{
    width: 11px;
    height: 11px;
    border-radius: 50%;
    background: #5EEAD4;
  }}
  .row.highlight .dot {{
    background: #E6BC65;
  }}
  .col-main {{
    flex: 1;
    min-width: 0;
    padding-right: 28px;
  }}
  .ev-title {{
    font-size: {title_size}px;
    font-weight: 800;
    color: #F7F4EE;
    line-height: 1.28;
    margin-bottom: 5px;
  }}
  .ev-desc {{
    font-size: {desc_size}px;
    font-weight: 500;
    color: #9CB3AD;
    line-height: 1.35;
  }}
  .col-takeaway {{
    width: 265px;
    flex-shrink: 0;
    border-left: 1.5px solid #23403B;
    padding-left: 24px;
    text-align: right;
  }}
  .row.highlight .col-takeaway {{
    border-left-color: #4B4223;
  }}
  .tk-label {{
    font-size: 15px;
    font-weight: 600;
    color: #7C9690;
    margin-bottom: 5px;
  }}
  .tk-value {{
    font-size: {tk_size}px;
    font-weight: 800;
    color: #E6ECEA;
    line-height: 1.25;
  }}
  .row.highlight .tk-value {{
    color: #F0C86E;
  }}
  .footer {{
    margin-top: 22px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 16px;
    font-weight: 500;
    color: #7C9690;
  }}
  .footer-right strong {{
    color: #F0C86E;
    font-weight: 700;
  }}
</style>
</head>
<body>
  <div class="canvas">
    <div>
      <div class="top-bar">
        <div class="badge">{badge}</div>
        <div class="date-range">{date_range}</div>
      </div>
      <div class="hero">
        <div class="headline">{headline_html}</div>
        <div class="subtitle">{subtitle}</div>
      </div>
    </div>
    <div class="rows">
      {rows_html}
    </div>
    <div class="footer">
      <div class="footer-left">{sources}</div>
      <div class="footer-right">{footer_right}</div>
    </div>
  </div>
</body>
</html>
"""


def _format_headline(text: str) -> str:
    """Allow wrapping highlighted spans in `==...==` to color them terracotta."""
    escaped = html.escape(text)
    return re.sub(r"==(.+?)==", r'<span class="accent">\1</span>', escaped)


def render_schedule_card(data: dict[str, Any], output_png: Path) -> Path:
    """Render a 1600x900 schedule card PNG from a structured dict."""
    items = (data.get("items") or [])[:5]
    n = len(items)
    if n >= 5:
        row_gap, row_pad_y, time_size, title_size, desc_size, tk_size = 11, 14, 24, 21, 15, 19
    elif n == 4:
        row_gap, row_pad_y, time_size, title_size, desc_size, tk_size = 16, 20, 27, 23, 17, 21
    else:
        row_gap, row_pad_y, time_size, title_size, desc_size, tk_size = 20, 26, 28, 25, 18, 22

    rows_parts: list[str] = []
    for item in items:
        cls = "row highlight" if item.get("highlight") else "row"
        tk_label = html.escape(str(item.get("takeaway_label") or "核心看点"))
        rows_parts.append(
            f"""<div class="{cls}">
        <div class="col-time">
          <div class="time-day">{html.escape(str(item.get("day", "")))}</div>
          <div class="time-main">{html.escape(str(item.get("time", "")))}</div>
        </div>
        <div class="dot-wrap"><div class="dot"></div></div>
        <div class="col-main">
          <div class="ev-title">{html.escape(str(item.get("title", "")))}</div>
          <div class="ev-desc">{html.escape(str(item.get("desc", "")))}</div>
        </div>
        <div class="col-takeaway">
          <div class="tk-label">{tk_label}</div>
          <div class="tk-value">{html.escape(str(item.get("takeaway", "")))}</div>
        </div>
      </div>"""
        )

    footer_handle = str(data.get("footer_handle") or "").strip()
    if footer_handle and not footer_handle.startswith("@"):
        footer_handle = f"@{footer_handle}"
    footer_tip = html.escape(str(data.get("footer_tip") or "建议收藏定闹钟"))
    if footer_handle:
        footer_right = f"<strong>{html.escape(footer_handle)}</strong> · {footer_tip}"
    else:
        footer_right = footer_tip

    html_doc = HTML_TEMPLATE.format(
        badge=html.escape(str(data.get("badge") or "今晚美股日程 · 北京时间")),
        date_range=html.escape(str(data.get("date_range") or "")),
        headline_html=_format_headline(str(data.get("headline") or "")),
        subtitle=html.escape(str(data.get("subtitle") or "")),
        rows_html="\n".join(rows_parts),
        sources=html.escape(str(data.get("sources") or "来源：公司财报日程、美国宏观经济日历")),
        footer_right=footer_right,
        row_gap=row_gap,
        row_pad_y=row_pad_y,
        time_size=time_size,
        title_size=title_size,
        desc_size=desc_size,
        tk_size=tk_size,
    )

    output_png.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1600, "height": 900}, device_scale_factor=1)
        page.set_content(html_doc, wait_until="load")
        page.screenshot(path=str(output_png), full_page=False)
        browser.close()
    return output_png


def main() -> None:
    ap = argparse.ArgumentParser(description="Render 1600x900 US stock schedule card PNG.")
    ap.add_argument("--input", required=True, help="Path to JSON spec file")
    ap.add_argument("--output", required=True, help="Output PNG path")
    args = ap.parse_args()
    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    out = render_schedule_card(data, Path(args.output))
    print(f"[ScheduleCard] Rendered: {out}")


if __name__ == "__main__":
    main()
