"""Render a 4:5 (1080x1350) static US market pulse PNG card using Playwright."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

MARKET_TEMPLATE_PATH = Path(__file__).parent / "templates" / "market_card.html"

COLOR_UP = "#22C55E"
COLOR_DOWN = "#EF4444"
COLOR_FLAT = "#94A3B8"

SESSION_CODES = {
    "premarket": "PREMARKET",
    "open": "OPEN",
    "intraday": "INTRADAY",
    "close": "CLOSE",
}


def _esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""))


def _chg_style(chg: float | None) -> tuple[str, str, str]:
    """Return (text_cls, border_cls, hex_color) for a percentage change."""
    if chg is None or chg == 0:
        return "flat", "border-flat", COLOR_FLAT
    if chg > 0:
        return "up", "border-up", COLOR_UP
    return "down", "border-down", COLOR_DOWN


def _fmt_price(price: float | None, is_btc: bool = False) -> str:
    if price is None:
        return "--"
    if is_btc or price >= 1000:
        return f"{price:,.0f}" if price >= 10000 else f"{price:,.2f}"
    return f"{price:.2f}"


def _fmt_chg(chg: float | None) -> str:
    if chg is None:
        return "--"
    val = 0.0 if abs(chg) < 0.005 else chg
    if val == 0.0:
        return "0.00%"
    return f"{val:+.2f}%"


def _build_sparkline_svg(
    values: list[float] | None,
    color: str,
    *,
    prev_close: float | None = None,
    price: float | None = None,
    grad_id: str = "sp0",
    width: int = 206,
    height: int = 54,
) -> str:
    """Build an inline SVG intraday sparkline with area fill and baseline."""
    pts_data = [float(v) for v in (values or []) if v is not None]
    if len(pts_data) < 2 and prev_close is not None and price is not None:
        pts_data = [float(prev_close), float(price)]

    if len(pts_data) < 2:
        mid = height / 2
        return (
            f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
            f'style="display:block;width:100%;height:{height}px;">'
            f'<line x1="0" y1="{mid:.1f}" x2="{width}" y2="{mid:.1f}" '
            f'stroke="{color}" stroke-opacity="0.35" stroke-dasharray="4 4" stroke-width="1.5"/>'
            f'</svg>'
        )

    all_vals = list(pts_data)
    if prev_close is not None:
        all_vals.append(float(prev_close))

    lo = min(all_vals)
    hi = max(all_vals)
    span = hi - lo or 1.0
    pad_y = 6.0
    usable_h = height - pad_y * 2

    def _y(val: float) -> float:
        return height - pad_y - ((val - lo) / span) * usable_h

    coords: list[tuple[float, float]] = []
    n = len(pts_data)
    for i, val in enumerate(pts_data):
        x = (i / (n - 1)) * width
        coords.append((x, _y(val)))

    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
    area = f"0,{height} {poly} {width},{height}"
    base_y = _y(float(prev_close)) if prev_close is not None else coords[0][1]
    end_x, end_y = coords[-1]

    return (
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'style="display:block;width:100%;height:{height}px;overflow:visible;">'
        f'  <defs>'
        f'    <linearGradient id="{grad_id}" x1="0" y1="0" x2="0" y2="1">'
        f'      <stop offset="0%" stop-color="{color}" stop-opacity="0.28"/>'
        f'      <stop offset="100%" stop-color="{color}" stop-opacity="0.0"/>'
        f'    </linearGradient>'
        f'  </defs>'
        f'  <polygon points="{area}" fill="url(#{grad_id})"/>'
        f'  <line x1="0" y1="{base_y:.1f}" x2="{width}" y2="{base_y:.1f}" '
        f'stroke="{color}" stroke-opacity="0.30" stroke-dasharray="3 3" stroke-width="1"/>'
        f'  <polyline points="{poly}" fill="none" stroke="{color}" '
        f'stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>'
        f'  <circle cx="{end_x:.1f}" cy="{end_y:.1f}" r="3.4" fill="{color}"/>'
        f'</svg>'
    )


def _build_momentum_meter(chg: float | None, color: str) -> str:
    """Render an 8-segment terminal momentum meter scaled by abs(change_pct)."""
    if chg is None or chg == 0:
        active = 0
    else:
        active = max(1, min(8, round(abs(chg) * 1.6)))
    segs = "".join(
        f'<span class="m-seg" style="background:{color};"></span>'
        if i < active
        else '<span class="m-seg"></span>'
        for i in range(8)
    )
    return f'<div class="t-meter">{segs}</div>'


def _render_sector_block(title: str, sub: str, items: list[dict[str, Any]]) -> str:
    rows = ""
    for q in items:
        txt_cls, _, color = _chg_style(q.get("change_pct"))
        is_btc = q.get("symbol") == "BTC-USD"
        price_str = _fmt_price(q.get("price"), is_btc=is_btc)
        if q.get("price") is not None:
            price_str = f"${price_str}"
        rows += (
            f'<div class="ticker-row">'
            f'  <span class="mono t-sym">{_esc(q.get("display_symbol"))}</span>'
            f'  <span class="t-name">{_esc(q.get("name"))}</span>'
            f'  <span class="mono tabular t-price">{price_str}</span>'
            f'  <span class="mono tabular t-chg {txt_cls}">{_fmt_chg(q.get("change_pct"))}</span>'
            f'  {_build_momentum_meter(q.get("change_pct"), color)}'
            f'</div>'
        )
    weight = max(1, len(items))
    return (
        f'<div class="sector-block" style="flex:{weight};">'
        f'  <div class="mono sector-head"><span>{title}</span><span class="sector-sub">{sub}</span></div>'
        f'  <div class="sector-rows">{rows}</div>'
        f'</div>'
    )


def render_market_card(snapshot: dict[str, Any], output_png: Path) -> Path:
    """Render snapshot dict into a 1080x1350 PNG image."""
    output_png.parent.mkdir(parents=True, exist_ok=True)
    summary = snapshot.get("summary", {})
    quotes = snapshot.get("quotes", {})
    session = snapshot.get("session", "close")
    session_code = SESSION_CODES.get(session, session.upper())
    session_cn = snapshot.get("session_cn", "盘面")

    sentiment = summary.get("sentiment", "震荡")
    sentiment_cls = (
        "up" if sentiment == "偏强" else ("down" if sentiment == "偏弱" else "flat")
    )

    bullets_html = "".join(
        f'<div class="bullet-row">'
        f'  <span class="mono bullet-tag">[0{i + 1} {_esc(b.get("label", ""))}]</span>'
        f'  <span class="bullet-text">{_esc(b.get("text", ""))}</span>'
        f'</div>'
        for i, b in enumerate(summary.get("card_bullets", [])[:3])
    )

    indices_html = ""
    for i, q in enumerate(quotes.get("indices", [])):
        txt_cls, border_cls, color = _chg_style(q.get("change_pct"))
        disp_sym = "SPX" if q.get("display_symbol") == "GSPC" else q.get("display_symbol")
        spark_svg = _build_sparkline_svg(
            q.get("sparkline"),
            color,
            prev_close=q.get("prev_close"),
            price=q.get("price"),
            grad_id=f"sp{i}",
        )
        indices_html += (
            f'<div class="index-panel {border_cls}">'
            f'  <div class="index-head">'
            f'    <span class="index-name">{_esc(q.get("name", disp_sym))}</span>'
            f'    <span class="mono index-sym">{_esc(disp_sym)}</span>'
            f'  </div>'
            f'  <div class="index-metrics">'
            f'    <span class="mono tabular index-price">{_fmt_price(q.get("price"))}</span>'
            f'    <span class="mono tabular index-chg {txt_cls}">{_fmt_chg(q.get("change_pct"))}</span>'
            f'  </div>'
            f'  <div class="spark-wrap">{spark_svg}</div>'
            f'</div>'
        )

    mag7 = quotes.get("mag7", [])
    semis = quotes.get("semis", [])

    if session == "premarket":
        ai_list = quotes.get("ai", [])
        mid = (len(ai_list) + 1) // 2
        sectors_left = (
            _render_sector_block("// MAG_7_PRE", "核心权重 · 盘前", mag7)
            + _render_sector_block("// AI_APPS_PRE", "AI 应用龙头", ai_list[:mid])
        )
        sectors_right = (
            _render_sector_block("// SEMIS_AI_PRE", "SOXX · 算力硬件", semis)
            + _render_sector_block("// AI_INFRA_PRE", "算力基建链", ai_list[mid:])
        )
    else:
        crypto_list = quotes.get("crypto", [])
        mid = (len(crypto_list) + 1) // 2
        sectors_left = (
            _render_sector_block("// MAG_7_LEADERS", "PX / CHG / MOM", mag7)
            + _render_sector_block("// CRYPTO_CORE", "BTC & PROXIES", crypto_list[:mid])
        )
        sectors_right = (
            _render_sector_block("// SEMIS_AI_CHAIN", "SOXX / HARDWARE", semis)
            + _render_sector_block("// CRYPTO_BETA", "MINERS & BROKERS", crypto_list[mid:])
        )

    movers_list = [
        q for q in quotes.get("scanner_movers", []) if q.get("change_pct") is not None
    ][:4]
    movers_html = ""
    for q in movers_list:
        txt_cls, _, _ = _chg_style(q.get("change_pct"))
        price_str = _fmt_price(q.get("price"))
        if q.get("price") is not None:
            price_str = f"${price_str}"
        movers_html += (
            f'<div class="mover-item">'
            f'  <span class="mono m-sym">{_esc(q.get("display_symbol"))}</span>'
            f'  <span class="mono tabular m-price">{price_str}</span>'
            f'  <span class="mono tabular m-chg {txt_cls}">{_fmt_chg(q.get("change_pct"))}</span>'
            f'</div>'
        )

    top_left = f"US.MKT.PULSE // {session_code} · {session_cn}"
    top_right_time = f'{snapshot.get("et_date", "")} {snapshot.get("et_time", "")} ET'
    headline = summary.get("card_headline", "美股盘面速览")

    template_url = MARKET_TEMPLATE_PATH.resolve().as_uri()
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome", headless=True)
        except Exception:
            browser = p.chromium.launch(headless=True)

        page = browser.new_page(viewport={"width": 1080, "height": 1350}, device_scale_factor=1)
        page.goto(template_url, wait_until="load")
        page.evaluate(
            """([tl, trTime, sentText, sentCls, hl, bullets, idxHtml, leftHtml, rightHtml, moversHtml]) => {
                document.getElementById('top-left').textContent = tl;
                document.getElementById('top-right-time').textContent = trTime;
                const dot = document.getElementById('status-dot');
                dot.className = 'status-dot ' + sentCls;
                const sentEl = document.getElementById('sentiment-text');
                sentEl.textContent = sentText;
                sentEl.className = 'bias-val ' + sentCls;
                document.getElementById('headline').textContent = hl;
                document.getElementById('bullets-box').innerHTML = bullets;
                document.getElementById('indices-grid').innerHTML = idxHtml;
                document.getElementById('sectors-left').innerHTML = leftHtml;
                document.getElementById('sectors-right').innerHTML = rightHtml;
                const strip = document.getElementById('movers-strip');
                if (moversHtml) {
                    document.getElementById('movers-items').innerHTML = moversHtml;
                    strip.style.display = 'flex';
                } else {
                    strip.style.display = 'none';
                }
            }""",
            [
                top_left,
                top_right_time,
                sentiment,
                sentiment_cls,
                headline,
                bullets_html,
                indices_html,
                sectors_left,
                sectors_right,
                movers_html,
            ],
        )
        page.screenshot(path=str(output_png))
        browser.close()

    print(f"[Render] Market card saved to {output_png}")
    return output_png
