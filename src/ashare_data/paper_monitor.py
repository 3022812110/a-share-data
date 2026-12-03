from __future__ import annotations

import json
import os
from datetime import datetime

from .db import get_connection
from .market_clock import get_a_share_market_status
from .paper_events import quote_is_recent
from .paper_orders import pending_limit_quotes, process_limit_orders
from .paper_trading import DEFAULT_ACCOUNT_ID, get_paper_portfolio
from .stock_market import fetch_market_snapshot, upsert_market_snapshot


PAPER_POLL_SECONDS = 30
CACHE_KEY = "paper_monitor"
STALE_HEARTBEAT_SECONDS = 3 * PAPER_POLL_SECONDS


def _positions_to_monitor():
    with get_connection() as connection:
        return [
            dict(row) for row in connection.execute(
                "SELECT account_id, stock_code, stock_name, market FROM paper_positions WHERE quantity > 0"
            )
        ]


def refresh_paper_monitor(market):
    if not market["is_open"]:
        process_limit_orders(market)
        return
    positions = _positions_to_monitor()
    stocks = {
        row["stock_code"]: row for row in [*positions, *pending_limit_quotes(market["trade_date"])]
    }
    error = None
    if stocks:
        try:
            upsert_market_snapshot(fetch_market_snapshot(list(stocks.values())))
        except Exception:
            error = "本轮行情请求或写入失败"
        # Fetching can take long enough to cross a session boundary.
        market = get_a_share_market_status()
    process_limit_orders(market)
    for account_id in {row["account_id"] for row in positions}:
        get_paper_portfolio(account_id=account_id)

    now = market["current_time"]
    with get_connection() as connection:
        previous = connection.execute(
            "SELECT payload_json FROM market_overview_cache WHERE cache_key = ?", (CACHE_KEY,),
        ).fetchone()
        last_success_at = json.loads(previous["payload_json"]).get("last_success_at") if previous else None
        if error is None:
            last_success_at = now
        connection.execute(
            """
            INSERT INTO market_overview_cache (cache_key, payload_json, source, fetched_at)
            VALUES (?, ?, 'paper_monitor', ?)
            ON CONFLICT(cache_key) DO UPDATE SET payload_json = excluded.payload_json, fetched_at = excluded.fetched_at
            """,
            (CACHE_KEY, json.dumps({"last_success_at": last_success_at, "error": error}, ensure_ascii=False), now),
        )


def load_paper_monitor_status():
    market = get_a_share_market_status()
    now = market["current_time"]
    with get_connection() as connection:
        row = connection.execute(
            "SELECT payload_json, fetched_at FROM market_overview_cache WHERE cache_key = ?", (CACHE_KEY,),
        ).fetchone()
        stocks = connection.execute(
            """
            WITH tracked AS (
                SELECT stock_code, stock_name FROM paper_positions WHERE account_id = ? AND quantity > 0
                UNION
                SELECT stock_code, stock_name FROM paper_limit_orders WHERE account_id = ? AND status = 'pending'
            )
            SELECT t.stock_code, COALESCE(s.stock_name, MAX(t.stock_name)) AS stock_name, s.book_time AS quote_time
            FROM tracked t LEFT JOIN stock_market_snapshot s ON s.stock_code = t.stock_code
            GROUP BY t.stock_code ORDER BY t.stock_code
            """,
            (DEFAULT_ACCOUNT_ID, DEFAULT_ACCOUNT_ID),
        ).fetchall()
    previous = json.loads(row["payload_json"]) if row else {}
    last_checked = row["fetched_at"] if row else None
    heartbeat_ok = last_checked is not None and (
        0 <= (datetime.fromisoformat(now) - datetime.fromisoformat(last_checked)).total_seconds()
        <= STALE_HEARTBEAT_SECONDS
    )
    items = []
    for stock in stocks:
        status = "paused"
        if market["is_open"]:
            status = "fresh" if quote_is_recent(stock["quote_time"], now, market["trade_date"]) else "stale"
        items.append({**dict(stock), "status": status})
    if os.environ.get("DISABLE_MARKET_AUTO_REFRESH") == "1":
        status = "disabled"
    elif not market["is_open"]:
        status = "closed" if market["calendar_ready"] else "calendar_missing"
    elif not heartbeat_ok or previous.get("error") or any(item["status"] == "stale" for item in items):
        status = "warning"
    else:
        status = "running"
    return {
        "status": status,
        "checked_at": now,
        "last_checked_at": last_checked,
        "last_success_at": previous.get("last_success_at"),
        "last_error": previous.get("error"),
        "stocks": items,
    }
