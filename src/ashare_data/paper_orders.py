from __future__ import annotations

import json
import math
from datetime import datetime

from .db import get_connection, init_db
from .market_clock import AFTERNOON_CLOSE, _session_for_time, china_now_str, get_a_share_market_status
from .paper_trading import DEFAULT_ACCOUNT_ID, _account_row, _estimate_trade, _normalize_quantity, execute_paper_fill
from .watchlist import normalize_stock_code


MAX_QUOTE_AGE_SECONDS = 60
MATCHING_RULE_VERSION = "book-v1"


def _public_order(row) -> dict:
    order = dict(row)
    order["plan"] = json.loads(order.pop("plan_json"))
    order["signal_time"] = order["signal_time"] or order["submitted_at"]
    return order


def submit_limit_order(
    *, request_id, stock_code, side, quantity, limit_price, note="", plan=None, signal_time: datetime | None = None,
):
    code = normalize_stock_code(stock_code)
    quantity = _normalize_quantity(quantity)
    price = float(limit_price)
    if not math.isfinite(price) or price <= 0 or price != round(price, 2):
        raise ValueError("限价必须为正数，最多两位小数")
    if side not in {"buy", "sell"}:
        raise ValueError("委托方向无效")
    if not request_id.strip():
        raise ValueError("委托请求编号不能为空")
    plan_json = json.dumps(plan or {}, ensure_ascii=False, sort_keys=True, allow_nan=False)
    request_values = (code, side, quantity, price, note.strip(), plan_json)
    init_db()
    market = get_a_share_market_status(refresh_if_missing=True)
    now = market["current_time"]
    entered_signal_time = china_now_str(signal_time) if signal_time is not None else None
    if entered_signal_time and entered_signal_time > now:
        raise ValueError("信号时间不能晚于委托提交时间")
    eligible = now if market["is_open"] else market["next_open"]
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        existing = connection.execute(
            "SELECT * FROM paper_limit_orders WHERE account_id = ? AND request_id = ?",
            (DEFAULT_ACCOUNT_ID, request_id),
        ).fetchone()
        if existing:
            fields = ("stock_code", "side", "quantity", "limit_price", "note", "plan_json")
            if tuple(existing[field] for field in fields) != request_values or (
                entered_signal_time is not None
                and entered_signal_time != (existing["signal_time"] or existing["submitted_at"])
            ):
                raise ValueError("该请求编号已用于另一笔委托")
            return _public_order(existing)
        if not eligible:
            raise ValueError("暂无可用交易日历，无法安排委托")
        _account_row(connection)
        stock = connection.execute(
            "SELECT stock_name, market FROM stock_market_snapshot WHERE stock_code = ?", (code,),
        ).fetchone()
        if not stock:
            raise ValueError("本地没有该股票行情")
        if stock["market"] == "SH" and code.startswith(("688", "689")):
            if quantity > 100_000 or (side == "buy" and quantity < 200):
                raise ValueError("科创板限价委托最多 100,000 股，买入至少 200 股")
        cursor = connection.execute(
            """
            INSERT INTO paper_limit_orders (
                account_id, request_id, stock_code, stock_name, market, side, quantity, limit_price, status,
                submitted_at, signal_time, trade_date, updated_at, last_reason, note, plan_json, matching_rule
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (DEFAULT_ACCOUNT_ID, request_id, code, stock["stock_name"], stock["market"],
             side, quantity, price, now, entered_signal_time or now, eligible[:10],
             now, "等待委托后的新盘口", note.strip(), plan_json, MATCHING_RULE_VERSION),
        )
        return _public_order(connection.execute("SELECT * FROM paper_limit_orders WHERE id = ?", (cursor.lastrowid,)).fetchone())


def list_limit_orders() -> list[dict]:
    init_db()
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM paper_limit_orders WHERE account_id = ?
            ORDER BY CASE WHEN status = 'pending' THEN 0 ELSE 1 END, id DESC LIMIT 100
            """,
            (DEFAULT_ACCOUNT_ID,),
        ).fetchall()
    return [_public_order(row) for row in rows]


def cancel_limit_order(order_id: int) -> dict:
    init_db()
    now = china_now_str()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT * FROM paper_limit_orders WHERE id = ? AND account_id = ?", (order_id, DEFAULT_ACCOUNT_ID),
        ).fetchone()
        if row is None:
            raise ValueError("委托不存在")
        if row["status"] not in {"pending", "cancelled"}:
            raise ValueError("该委托已结束")
        if row["status"] == "pending":
            connection.execute(
                "UPDATE paper_limit_orders SET status = 'cancelled', last_reason = '已手动撤单', updated_at = ? WHERE id = ?",
                (now, order_id),
            )
            row = connection.execute("SELECT * FROM paper_limit_orders WHERE id = ?", (order_id,)).fetchone()
        return _public_order(row)


def pending_limit_quotes(trade_date: str) -> list[dict]:
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT DISTINCT stock_code, stock_name, market
            FROM paper_limit_orders WHERE status = 'pending' AND trade_date = ?
            """,
            (trade_date,),
        ).fetchall()
    return [dict(row) for row in rows]


def _quote_for_fill(connection, order, now):
    snapshot = connection.execute(
        """
        SELECT market, book_time, best_bid, best_ask, bid_lots, ask_lots, limit_up_price, limit_down_price
        FROM stock_market_snapshot WHERE stock_code = ?
        """,
        (order["stock_code"],),
    ).fetchone()
    if not snapshot or not snapshot["book_time"]:
        return None, None, "等待有效盘口时间"
    quote_time = snapshot["book_time"]
    try:
        quote_at = datetime.fromisoformat(quote_time)
    except ValueError:
        return quote_time, None, "盘口时间无效"
    quote_session = _session_for_time(quote_at.time())
    if (quote_time <= order["submitted_at"] or quote_at.date() != now.date()
        or quote_session != _session_for_time(now.time())
        or not 0 <= (now - quote_at).total_seconds() <= MAX_QUOTE_AGE_SECONDS):
        return quote_time, None, "等待委托后同交易时段的新鲜盘口"
    bid, ask = snapshot["best_bid"], snapshot["best_ask"]
    buying = order["side"] == "buy"
    quote = ask if buying else bid
    lots = snapshot["ask_lots"] if buying else snapshot["bid_lots"]
    if not bid or not ask or not 0 < bid < ask or not lots or lots <= 0:
        return quote_time, quote, "盘口缺少可验证的对手盘，可能封板或停牌"
    upper, lower = snapshot["limit_up_price"], snapshot["limit_down_price"]
    if not upper or not lower or not 0 < lower < upper:
        return quote_time, quote, "缺少有效涨跌停价，等待可核验盘口"
    if not lower <= order["limit_price"] <= upper:
        return quote_time, quote, "委托限价超出当日涨跌停价"
    if not lower <= bid < ask <= upper:
        return quote_time, quote, "盘口价格超出当日涨跌停价"
    already_filled = connection.execute(
        """
        SELECT COALESCE(SUM(quantity), 0) FROM paper_limit_orders
        WHERE status = 'filled' AND stock_code = ? AND side = ? AND quote_time = ?
        """,
        (order["stock_code"], order["side"], quote_time),
    ).fetchone()[0]
    if lots * 100 - already_filled < order["quantity"]:
        return quote_time, quote, "一档可见数量不足，等待整笔成交机会"
    execution = _estimate_trade(quote, order["quantity"], side=order["side"], market=snapshot["market"])["execution_price"]
    if not lower <= execution <= upper:
        return quote_time, quote, "计入滑点后超出当日涨跌停价"
    if (buying and execution > order["limit_price"]) or (not buying and execution < order["limit_price"]):
        return quote_time, quote, "计入滑点后未达到限价"
    return quote_time, quote, None


def process_limit_orders(market: dict | None = None) -> int:
    market = market if market is not None else get_a_share_market_status()
    now = datetime.fromisoformat(market["current_time"])
    today = market["trade_date"]
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """
            UPDATE paper_limit_orders
            SET status = 'expired', updated_at = ?, last_reason = '有效期结束 · ' || last_reason
            WHERE status = 'pending' AND (trade_date < ? OR (trade_date = ? AND ?))
            """,
            (market["current_time"], today, today, now.time() > AFTERNOON_CLOSE),
        )
        if not market["is_open"]:
            return 0
        orders = connection.execute(
            "SELECT * FROM paper_limit_orders WHERE status = 'pending' AND trade_date = ? ORDER BY id", (today,),
        ).fetchall()
        filled = 0
        for order in orders:
            quote_time, quote_price, reason = _quote_for_fill(connection, order, now)
            result = None
            if reason is None:
                connection.execute("SAVEPOINT paper_order_fill")
                try:
                    result = execute_paper_fill(
                        connection, stock_code=order["stock_code"], side=order["side"], quantity=order["quantity"],
                        trade_date=today, price=quote_price, note=order["note"],
                        plan=json.loads(order["plan_json"]), account_id=order["account_id"],
                    )
                except ValueError as error:
                    connection.execute("ROLLBACK TO paper_order_fill")
                    reason = str(error)
                finally:
                    connection.execute("RELEASE paper_order_fill")
            connection.execute(
                """
                UPDATE paper_limit_orders
                SET status = ?, updated_at = ?, last_reason = ?, quote_time = ?, quote_price = ?,
                    fill_trade_id = ?, fill_price = ? WHERE id = ?
                """,
                ("filled" if result else "pending", market["current_time"], reason or "按可见一档盘口模拟成交",
                 quote_time, quote_price, result["trade_id"] if result else None, result["price"] if result else None, order["id"]),
            )
            filled += result is not None
    return filled
