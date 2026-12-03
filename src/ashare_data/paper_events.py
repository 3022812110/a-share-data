from __future__ import annotations

import json
from datetime import date, datetime

from .market_clock import AFTERNOON_CLOSE, CHINA_TZ, MORNING_CLOSE, _session_for_time


TIMELINE_LIMIT = 60
MAX_POSITION_QUOTE_AGE_SECONDS = 60


def _local_time(value: str) -> str:
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if timestamp.tzinfo is not None:
        timestamp = timestamp.astimezone(CHINA_TZ)
    return timestamp.strftime("%Y-%m-%d %H:%M:%S")


def quote_is_recent(quote_time: str | None, observed_at: str, as_of: str) -> bool:
    if not quote_time or quote_time[:10] != as_of:
        return False
    try:
        quote = datetime.fromisoformat(quote_time)
    except ValueError:
        return False
    observation = datetime.fromisoformat(observed_at)
    if quote.tzinfo is not None or quote > observation:
        return False
    session = _session_for_time(observation.time())
    if observation.date().isoformat() == as_of and session in {"morning", "afternoon"}:
        return (
            _session_for_time(quote.time()) == session
            and (observation - quote).total_seconds() <= MAX_POSITION_QUOTE_AGE_SECONDS
        )
    close = MORNING_CLOSE if observation.date().isoformat() == as_of and session == "lunch_break" else AFTERNOON_CLOSE
    expected_close = datetime.combine(quote.date(), close)
    return (expected_close - quote).total_seconds() <= MAX_POSITION_QUOTE_AGE_SECONDS


def _insert_event(connection, *, account_id, stock, plan_id, event_type, occurred_at, details, risk_key=None):
    connection.execute(
        """
        INSERT INTO paper_position_events (
            account_id, stock_code, stock_name, plan_id, event_type, occurred_at, details_json, risk_key
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(account_id, stock_code, risk_key) DO NOTHING
        """,
        (
            account_id, stock["stock_code"], stock["stock_name"], plan_id, event_type,
            occurred_at, json.dumps(details, ensure_ascii=False), risk_key,
        ),
    )


def record_plan_event(connection, *, account_id, stock, plan_id, event_type, timestamp, details):
    _insert_event(
        connection, account_id=account_id, stock=stock, plan_id=plan_id,
        event_type=event_type, occurred_at=_local_time(timestamp), details=details,
    )


def _held_trading_days(connection, opened_date: str, as_of: str) -> int | None:
    elapsed = (date.fromisoformat(as_of) - date.fromisoformat(opened_date)).days
    if elapsed < 0:
        return None
    row = connection.execute(
        """
        SELECT COUNT(*) AS calendar_days, COALESCE(SUM(trade_status = 1), 0) AS trading_days
        FROM trade_calendar
        WHERE trade_date > ? AND trade_date <= ?
        """,
        (opened_date, as_of),
    ).fetchone()
    return int(row["trading_days"]) if row["calendar_days"] == elapsed else None


def record_position_risks(connection, *, account_id, positions, total_assets, as_of, trade_gate, observed_at):
    position_limit = float(trade_gate.get("max_single_position_pct") or 0)
    active_risks = []

    for position in positions:
        opened_at = _local_time(position["opened_at"])
        first_trade_time = position.get("first_trade_time") or opened_at
        opened_date = first_trade_time[:10]
        quote_time = position.get("risk_quote_time") or ""
        price = float(position.get("current_price") or 0)
        triggers = []

        if price > 0 and quote_time >= first_trade_time and quote_is_recent(quote_time, observed_at, as_of):
            stop = float(position.get("stop_loss_price") or 0)
            target = float(position.get("take_profit_price") or 0)
            weight = float(position.get("market_value") or 0) / total_assets * 100 if total_assets > 0 else 0
            quote = {"price": price, "quote_time": quote_time}
            if stop > 0 and price <= stop:
                triggers.append(("stop_loss", stop, {**quote, "threshold": stop}))
            if target > 0 and price >= target:
                triggers.append(("take_profit", target, {**quote, "threshold": target}))
            if 0 < position_limit < weight:
                triggers.append(("position_limit", position_limit, {
                    **quote, "position_pct": round(weight, 2), "threshold": position_limit,
                }))

        planned_days = int(position.get("planned_holding_days") or 0)
        if planned_days > 0:
            held_days = _held_trading_days(connection, opened_date, as_of)
            if held_days is not None and held_days >= planned_days:
                triggers.append(("plan_due", planned_days, {
                    "held_days": held_days, "threshold": planned_days, "as_of": as_of,
                }))

        if triggers and not connection.execute(
            """
            SELECT 1 FROM paper_positions p
            LEFT JOIN paper_trade_plans tp ON tp.id = ?
            WHERE p.account_id = ? AND p.stock_code = ?
              AND p.opened_at = ? AND p.updated_at = ?
              AND tp.updated_at IS ?
            """,
            (
                position["plan_id"], account_id, position["stock_code"],
                position["opened_at"], position["position_updated_at"], position["plan_updated_at"],
            ),
        ).fetchone():
            continue

        for event_type, threshold, details in triggers:
            plan_id = position.get("plan_id")
            risk_key = json.dumps([first_trade_time, plan_id, event_type, threshold])
            _insert_event(
                connection, account_id=account_id, stock=position, plan_id=plan_id,
                event_type=event_type, occurred_at=observed_at, details=details, risk_key=risk_key,
            )
            active_risks.append({
                "id": f'{position["stock_code"]}-{event_type}',
                "stock_code": position["stock_code"], "stock_name": position["stock_name"],
                "event_type": event_type, "details": details,
            })
    return active_risks


def load_position_events(connection, *, account_id, trades):
    rows = connection.execute(
        """
        SELECT id, stock_code, stock_name, plan_id, event_type, occurred_at, details_json
        FROM paper_position_events
        WHERE account_id = ?
        ORDER BY occurred_at DESC, id DESC
        LIMIT ?
        """,
        (account_id, TIMELINE_LIMIT),
    ).fetchall()
    events = []
    for row in rows:
        event = dict(row)
        event["details"] = json.loads(event.pop("details_json"))
        event["id"] = f'event-{row["id"]}'
        events.append(event)
    for trade in trades:
        events.append({
            "id": f'trade-{trade["id"]}',
            "stock_code": trade["stock_code"], "stock_name": trade["stock_name"],
            "plan_id": trade["plan_id"], "event_type": trade["side"],
            "occurred_at": trade["trade_time"],
            "details": {
                key: trade.get(key) for key in ("quantity", "price", "note", "realized_pnl")
            },
        })
    events.sort(key=lambda event: (event["occurred_at"], int(event["id"].split("-")[1])), reverse=True)
    return events[:TIMELINE_LIMIT]
