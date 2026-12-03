from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date

from .db import get_connection
from .market_clock import china_now, completed_calendar_cutoff
from .market_regime import classify_market_regime, ensure_market_index_history, load_market_index_history
from .paper_orders import MATCHING_RULE_VERSION
from .paper_trading import DEFAULT_ACCOUNT_ID


BENCHMARK_CODE = "SH000300"
BENCHMARK_NAME = "沪深300价格指数"
LEGACY_RULE = "instant"


def _pct(value, base):
    return round((value / base - 1) * 100, 4) if value is not None and base and base > 0 else None


def _mark_to_market(trades, sessions, closes, initial_cash):
    cash = initial_cash
    positions = defaultdict(int)
    pending = iter(trades)
    trade = next(pending, None)
    peak = initial_cash
    drawdown = 0.0
    marks = []
    for day in sessions:
        while trade is not None and trade["trade_date"] <= day:
            buying = trade["side"] == "buy"
            net = trade["net_amount"]
            if net is None:
                net = trade["amount"] + (trade["total_fees"] if buying else -trade["total_fees"])
            cash = round(cash + (-net if buying else net), 2)
            positions[trade["stock_code"]] += trade["quantity"] if buying else -trade["quantity"]
            if positions[trade["stock_code"]] == 0:
                del positions[trade["stock_code"]]
            trade = next(pending, None)

        missing = [code for code in positions if not closes.get((code, day))]
        assets = None
        if not missing:
            assets = round(cash + sum(closes[(code, day)] * quantity for code, quantity in positions.items()), 2)
            peak = max(peak, assets)
            if peak > 0:
                drawdown = min(drawdown, _pct(assets, peak))
        marks.append({
            "trade_date": day, "total_assets": assets, "cash_balance": cash,
            "account_return_pct": _pct(assets, initial_cash), "missing_stock_codes": sorted(missing),
        })
    return marks, drawdown if initial_cash > 0 and any(mark["total_assets"] is not None for mark in marks) else None


def _closed_positions(trades):
    active = {}
    closed = []
    for trade in trades:
        code = trade["stock_code"]
        if code not in active:
            active[code] = {
                "id": trade["id"], "stock_code": code, "stock_name": trade["stock_name"],
                "entry_date": trade["trade_date"], "quantity": 0, "net_pnl": 0.0, "fees": 0.0, "rules": set(),
            }
        item = active[code]
        buying = trade["side"] == "buy"
        item["quantity"] += trade["quantity"] if buying else -trade["quantity"]
        item["fees"] += trade["total_fees"]
        item["rules"].add(trade["matching_rule"])
        if not buying:
            item["net_pnl"] += trade["realized_pnl"]
        if item["quantity"] == 0:
            closed.append({
                **{key: value for key, value in item.items() if key not in {"rules", "quantity"}},
                "exit_date": trade["trade_date"], "net_pnl": round(item["net_pnl"], 2),
                "fees": round(item["fees"], 2),
                "matching_rule": next(iter(item["rules"])) if len(item["rules"]) == 1 else "mixed",
            })
            del active[code]
    return closed


def _group_positions(positions, key, initial_groups=()):
    groups = {label: [] for label in initial_groups}
    for row in positions:
        groups.setdefault(row[key], []).append(row)
    return [
        {
            "group": label, "closed_count": len(group),
            "win_rate_pct": round(sum(row["net_pnl"] > 0 for row in group) / len(group) * 100, 2) if group else None,
            "net_pnl": round(sum(row["net_pnl"] for row in group), 2),
            "fees": round(sum(row["fees"] for row in group), 2),
        }
        for label, group in groups.items()
    ]


def _order_statistics(rows):
    stats = []
    for rule, counts in rows.items():
        finished = sum(counts[state] for state in ("filled", "cancelled", "expired"))
        stats.append({
            "matching_rule": rule, **{state: counts[state] for state in ("filled", "cancelled", "expired", "pending")},
            "finished_count": finished, "fill_rate_pct": round(counts["filled"] / finished * 100, 2) if finished else None,
        })
    return stats


def load_paper_performance(*, now=None):
    current = now if now is not None else china_now()
    cutoff = completed_calendar_cutoff(current).isoformat()
    with get_connection() as connection:
        connection.execute("BEGIN")
        account = connection.execute(
            "SELECT initial_cash FROM paper_accounts WHERE account_id = ?", (DEFAULT_ACCOUNT_ID,),
        ).fetchone()
        trades = [dict(row) for row in connection.execute(
            """
            SELECT t.id, t.stock_code, t.stock_name, t.side, t.quantity, t.amount, t.total_fees, t.net_amount,
                   t.realized_pnl, substr(t.trade_time, 1, 10) AS trade_date,
                   COALESCE(o.matching_rule, ?) AS matching_rule
            FROM paper_trades t LEFT JOIN paper_limit_orders o ON o.fill_trade_id = t.id AND o.account_id = t.account_id
            WHERE t.account_id = ? ORDER BY t.trade_time, t.id
            """,
            (LEGACY_RULE, DEFAULT_ACCOUNT_ID),
        )]
        order_rows = connection.execute(
            """
            SELECT matching_rule, status, COUNT(*) AS count FROM paper_limit_orders WHERE account_id = ?
            GROUP BY matching_rule, status ORDER BY matching_rule, status
            """,
            (DEFAULT_ACCOUNT_ID,),
        ).fetchall()
        starting_date = trades[0]["trade_date"] if trades and trades[0]["trade_date"] <= cutoff else None
        sessions, benchmark, closes = [], {}, {}
        anchor = None
        calendar_missing_days = 0
        if starting_date:
            anchor = connection.execute(
                "SELECT MAX(trade_date) FROM trade_calendar WHERE trade_date < ? AND trade_status = 1",
                (starting_date,),
            ).fetchone()[0]
            if anchor:
                baseline_days = (date.fromisoformat(starting_date) - date.fromisoformat(anchor)).days
                known_days = connection.execute(
                    "SELECT COUNT(*) FROM trade_calendar WHERE trade_date >= ? AND trade_date < ?",
                    (anchor, starting_date),
                ).fetchone()[0]
                if known_days != baseline_days:
                    anchor = None
            calendar = connection.execute(
                "SELECT trade_date, trade_status FROM trade_calendar WHERE trade_date BETWEEN ? AND ? ORDER BY trade_date",
                (starting_date, cutoff),
            ).fetchall()
            sessions = [row["trade_date"] for row in calendar if row["trade_status"] == 1]
            calendar_missing_days = (date.fromisoformat(cutoff) - date.fromisoformat(starting_date)).days + 1 - len(calendar)
            closes = {
                (row["stock_code"], row["trade_date"]): row["close"]
                for row in connection.execute(
                    """
                    SELECT stock_code, trade_date, close FROM daily_bars
                    WHERE adjust_type = 0 AND k_type = 1 AND trade_date BETWEEN ? AND ?
                      AND low > 0 AND low <= MIN(open, close) AND high >= MAX(open, close)
                      AND stock_code IN (SELECT DISTINCT stock_code FROM paper_trades WHERE account_id = ?)
                    """,
                    (starting_date, cutoff, DEFAULT_ACCOUNT_ID),
                )
            }
            benchmark = {
                row["trade_date"]: row["close"] for row in connection.execute(
                    """
                    SELECT trade_date, close FROM market_index_daily_bars
                    WHERE index_code = ? AND trade_date BETWEEN ? AND ? AND close > 0
                    """,
                    (BENCHMARK_CODE, anchor or starting_date, cutoff),
                )
            }

    initial_cash = account["initial_cash"]
    marks, drawdown = _mark_to_market(trades, sessions, closes, initial_cash)
    benchmark_base = benchmark.get(anchor)
    for mark in marks:
        mark["benchmark_return_pct"] = _pct(benchmark.get(mark["trade_date"]), benchmark_base)
    latest = marks[-1] if marks else {}
    missing_mark_days = sum(mark["total_assets"] is None for mark in marks)
    benchmark_days = sum(mark["benchmark_return_pct"] is not None for mark in marks)

    closed = _closed_positions(trades)
    realized = round(sum(trade["realized_pnl"] for trade in trades if trade["side"] == "sell"), 2)
    regime_index = load_market_index_history() if closed else None
    regimes = {}
    for item in closed:
        entry = item["entry_date"]
        if entry not in regimes:
            regimes[entry] = classify_market_regime(regime_index, as_of_date=entry)["regime"]
        item["entry_regime"] = regimes[entry]
        item["contribution_pct"] = round(item["net_pnl"] / realized * 100, 2) if realized > 0 else None

    orders = defaultdict(Counter, {MATCHING_RULE_VERSION: Counter()})
    for row in order_rows:
        orders[row["matching_rule"]][row["status"]] = row["count"]
    account_return = latest.get("account_return_pct")
    benchmark_return = latest.get("benchmark_return_pct")
    return {
        "account": {
            "initial_cash": initial_cash, "start_date": starting_date, "end_date": latest.get("trade_date"),
            "anchor_date": anchor, "total_assets": latest.get("total_assets"),
            "return_pct": account_return, "max_drawdown_pct": drawdown,
            "drawdown_is_partial": bool(missing_mark_days or calendar_missing_days),
            "realized_pnl": realized, "total_fees": round(sum(row["total_fees"] for row in trades), 2),
            "completed_days": len(marks), "missing_mark_days": missing_mark_days,
            "missing_calendar_days": calendar_missing_days,
        },
        "benchmark": {
            "name": BENCHMARK_NAME, "code": BENCHMARK_CODE, "return_pct": benchmark_return,
            "covered_days": benchmark_days, "excess_pp": (
                round(account_return - benchmark_return, 4) if account_return is not None and benchmark_return is not None else None
            ),
        },
        "series": marks,
        "by_execution": _group_positions(closed, "matching_rule", (LEGACY_RULE, MATCHING_RULE_VERSION)),
        "by_market_regime": _group_positions(closed, "entry_regime"),
        "closed_positions": sorted(closed, key=lambda item: (item["exit_date"], item["id"]), reverse=True),
        "orders": _order_statistics(orders),
    }


def refresh_performance_benchmark():
    cutoff = completed_calendar_cutoff().isoformat()
    ensure_market_index_history(BENCHMARK_CODE, limit=1000, end_date=cutoff)
    return load_paper_performance()
