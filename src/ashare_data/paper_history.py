from __future__ import annotations

import math
from datetime import date, timedelta
from threading import Lock

from .akshare_client import fetch_akshare_daily_bars
from .baostock_client import fetch_baostock_daily_bars
from .db import get_connection
from .eastmoney_kline import fetch_stock_kline
from .market_clock import china_now, completed_calendar_cutoff, sync_trade_calendar_year
from .paper_trading import DEFAULT_ACCOUNT_ID
from .sync import upsert_daily_bar_rows
from .watchlist import normalize_stock_code


_BACKFILL_LOCK = Lock()
_PRICE_FIELDS = ("open", "close", "high", "low")


def _holding_periods(trades, cutoff):
    periods = {}
    balances = {}
    opened = {}
    for trade in trades:
        code = trade["stock_code"]
        day = trade["trade_date"]
        if code not in periods:
            periods[code] = {"stock_code": code, "stock_name": trade["stock_name"], "periods": []}
        previous = balances.get(code, 0)
        remaining = previous + (trade["quantity"] if trade["side"] == "buy" else -trade["quantity"])
        if previous <= 0 < remaining:
            opened[code] = day
        if remaining <= 0:
            if code in opened:
                periods[code]["periods"].append((opened.pop(code), day))
            remaining = 0
        balances[code] = remaining
    for code, start in opened.items():
        periods[code]["periods"].append((start, cutoff))
    return periods.values()


def _cover_dates(periods):
    days = set()
    for start, end in periods:
        start_date = date.fromisoformat(start)
        day_count = (date.fromisoformat(end) - start_date).days + 1
        days.update((start_date + timedelta(days=offset)).isoformat() for offset in range(day_count))
    return days


def _valid_prices(row):
    prices = [row[field] for field in _PRICE_FIELDS]
    if any(price is None or not math.isfinite(price) or price <= 0 for price in prices):
        return False
    opening, close, high, low = prices
    return low <= min(opening, close) and high >= max(opening, close)


def load_paper_history_coverage(*, now=None):
    current = now if now is not None else china_now()
    cutoff = completed_calendar_cutoff(current).isoformat()
    items = []
    with get_connection() as connection:
        trades = connection.execute(
            """
            SELECT stock_code, stock_name, side, quantity, substr(trade_time, 1, 10) AS trade_date
            FROM paper_trades WHERE account_id = ? AND substr(trade_time, 1, 10) <= ?
            ORDER BY trade_time, id
            """,
            (DEFAULT_ACCOUNT_ID, cutoff),
        ).fetchall()
        holding_periods = _holding_periods(trades, cutoff)
        if not holding_periods:
            return {"as_of": cutoff, "adjustment": "none", "items": []}
        earliest = min(row["trade_date"] for row in trades)
        calendar = {
            row["trade_date"]: row["trade_status"] for row in connection.execute(
                "SELECT trade_date, trade_status FROM trade_calendar WHERE trade_date BETWEEN ? AND ?",
                (earliest, cutoff),
            )
        }
        for stock in holding_periods:
            calendar_days = _cover_dates(stock["periods"])
            if not calendar_days:
                continue
            expected = {day for day in calendar_days if calendar.get(day) == 1}
            bars = connection.execute(
                """
                SELECT trade_date, open, close, high, low, source
                FROM daily_bars
                WHERE stock_code = ? AND adjust_type = 0 AND k_type = 1 AND trade_date BETWEEN ? AND ?
                """,
                (stock["stock_code"], min(calendar_days), max(calendar_days)),
            ).fetchall()
            present = {bar["trade_date"]: bar for bar in bars if bar["trade_date"] in expected}
            valid = {day for day, bar in present.items() if _valid_prices(bar)}
            items.append({
                "stock_code": stock["stock_code"], "stock_name": stock["stock_name"],
                "start_date": min(calendar_days), "end_date": max(calendar_days),
                "expected_days": len(expected), "covered_days": len(valid),
                "missing_dates": sorted(expected - present.keys()),
                "invalid_dates": sorted(present.keys() - valid),
                "calendar_missing_dates": sorted(calendar_days - calendar.keys()),
                "sources": sorted({present[day]["source"] for day in valid}),
            })
    return {"as_of": cutoff, "adjustment": "none", "items": sorted(items, key=lambda item: item["stock_code"])}


def _fetch_kline_rows(code, start, end):
    result = fetch_stock_kline(code, interval="day", adjust="none", limit=1000, end=end.replace("-", ""))
    return [
        {
            "stock_code": code, "trade_date": str(row["time"])[:10], "trade_time": str(row["time"])[:10] + " 15:00:00",
            **{field: row.get(field) for field in (*_PRICE_FIELDS, "volume", "amount", "change_pct", "turnover_ratio")},
            "change": row.get("change_amount"), "pre_close": None, "source": result.get("source") or "eastmoney",
        }
        for row in result.get("items", [])
        if start <= str(row.get("time") or "")[:10] <= end
    ]


def _repair_sources(code, start, end):
    yield "akshare", lambda: fetch_akshare_daily_bars(code, start, end, adjust_type=0).to_dict(orient="records")
    yield "eastmoney/tencent", lambda: _fetch_kline_rows(code, start, end)
    yield "baostock", lambda: fetch_baostock_daily_bars(code, start, end, adjustflag="3").to_dict(orient="records")


def backfill_paper_history(stock_code):
    code = normalize_stock_code(stock_code)
    if not _BACKFILL_LOCK.acquire(blocking=False):
        raise ValueError("正在补行情，稍后再试")
    try:
        coverage = load_paper_history_coverage()
        entry = next((item for item in coverage["items"] if item["stock_code"] == code), None)
        if not entry:
            raise ValueError("该股票没有可复盘的模拟持仓区间")
        providers_unavailable = []
        for year in sorted({int(day[:4]) for day in entry["calendar_missing_dates"]}):
            try:
                sync_trade_calendar_year(year)
            except Exception:
                providers_unavailable.append(f"交易日历 {year}")
        if entry["calendar_missing_dates"]:
            coverage = load_paper_history_coverage()
            entry = next(item for item in coverage["items"] if item["stock_code"] == code)
        missing = set(entry["missing_dates"] + entry["invalid_dates"])
        started_missing = set(missing)
        if missing:
            for source, fetch in _repair_sources(code, min(missing), max(missing)):
                if not missing:
                    break
                try:
                    quotes = fetch()
                except Exception:
                    providers_unavailable.append(source)
                    continue
                fetched_at = china_now().isoformat()
                usable = {
                    bar["trade_date"]: {**bar, "adjust_type": 0, "k_type": 1, "fetched_at": fetched_at}
                    for bar in quotes
                    if bar.get("stock_code") == code and bar.get("trade_date") in missing and _valid_prices(bar)
                }
                upsert_daily_bar_rows(list(usable.values()), preserve_valid=True)
                missing.difference_update(usable)
        coverage = load_paper_history_coverage()
        result = next(item for item in coverage["items"] if item["stock_code"] == code)
        remaining = set(result["missing_dates"] + result["invalid_dates"])
        return {
            "coverage": coverage, "filled_days": len(started_missing - remaining),
            "providers_unavailable": providers_unavailable,
        }
    finally:
        _BACKFILL_LOCK.release()
