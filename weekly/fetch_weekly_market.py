"""Fetch weekly (5-day / 7-day) market snapshots & sparkline series for US stocks, AI, and Crypto."""

from __future__ import annotations

from typing import Any

WEEKLY_TICKERS = [
    {"symbol": "^GSPC", "name": "标普500", "short": "SPX", "category": "us_stock"},
    {"symbol": "^NDX", "name": "纳指100", "short": "NDX", "category": "us_stock"},
    {"symbol": "NVDA", "name": "英伟达", "short": "NVDA", "category": "ai"},
    {"symbol": "BTC-USD", "name": "比特币", "short": "BTC", "category": "crypto"},
    {"symbol": "ETH-USD", "name": "以太坊", "short": "ETH", "category": "crypto"},
    {"symbol": "GC=F", "name": "现货黄金", "short": "GOLD", "category": "macro"},
]


def _format_price(symbol: str, value: float) -> str:
    if symbol in ("BTC-USD", "^GSPC", "^NDX", "GC=F"):
        return f"{value:,.0f}"
    if value >= 1000:
        return f"{value:,.1f}"
    return f"{value:,.2f}"


def fetch_weekly_snapshot() -> list[dict[str, Any]]:
    """Pull weekly % change and normalized sparkline points via yfinance."""
    try:
        import yfinance as yf
    except Exception as exc:
        print(f"[MARKET] yfinance unavailable ({exc}); keeping script defaults.")
        return []

    results: list[dict[str, Any]] = []
    for spec in WEEKLY_TICKERS:
        sym = spec["symbol"]
        try:
            hist = yf.Ticker(sym).history(period="10d", interval="1d")
            closes = [float(x) for x in hist["Close"].dropna().tolist()]
            if len(closes) < 2:
                continue
            window = closes[-6:] if len(closes) >= 6 else closes
            start_p, end_p = window[0], window[-1]
            pct = ((end_p - start_p) / start_p) * 100.0 if start_p else 0.0
            sign = "+" if pct >= 0 else ""
            results.append(
                {
                    "symbol": spec["short"],
                    "name": spec["name"],
                    "category": spec["category"],
                    "price": _format_price(sym, end_p),
                    "change_pct": f"{sign}{pct:.1f}%",
                    "is_up": pct >= 0,
                    "sparkline": [round(v, 2) for v in window],
                }
            )
        except Exception as exc:
            print(f"[MARKET] Failed fetching {sym}: {exc}")
    return results


if __name__ == "__main__":
    import json

    print(json.dumps(fetch_weekly_snapshot(), ensure_ascii=False, indent=2))
