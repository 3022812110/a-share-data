from __future__ import annotations

import json
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from threading import Lock

from .baostock_client import fetch_stock_industries
from .db import get_connection
from .market_clock import CHINA_TZ, china_now, completed_calendar_cutoff
from .market_feeds import fetch_sina_industry_memberships, fetch_stock_notices


SELECTION_RULE_VERSION = "research-v1"
_RESEARCH_LOCK = Lock()
_NOTICE_LOOKBACK_DAYS = 14
_UNCLASSIFIED_INDUSTRIES = {"其它行业", "其他行业", "未知", "--"}

_STOP_TERMS = ("退市风险警示", "终止上市", "被立案", "立案告知书", "股票停牌")
_REVIEW_TERMS = ("减持计划", "拟减持", "业绩预亏", "重大诉讼", "限售股上市流通")
_EXCLUDED_TERMS = ("撤销退市风险警示", "撤销其他风险警示", "解除退市风险警示", "终止上市公司筹划")


def _time(value):
    if not value:
        return None
    value = str(value).replace("Z", "+00:00")
    # Eastmoney uses a colon before fractional seconds in announcement times.
    if len(value) > 19 and value[19] == ":":
        value = value[:19] + "." + value[20:]
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        return stamp.replace(tzinfo=CHINA_TZ)
    return stamp.astimezone(CHINA_TZ)


def _classify_notices(rows, now):
    matches = []
    for row in rows:
        title = str(row.get("title") or "")
        published = _time(row.get("display_time")) or _time(row.get("notice_date"))
        if not published or not now - timedelta(days=_NOTICE_LOOKBACK_DAYS) <= published <= now:
            continue
        if any(term in title for term in _EXCLUDED_TERMS):
            continue
        level = "high" if any(term in title for term in _STOP_TERMS) else (
            "review" if any(term in title for term in _REVIEW_TERMS) else None
        )
        if level:
            matches.append({
                "title": title, "notice_date": published.date().isoformat(),
                "level": level, "url": row.get("url"),
            })
    return sorted(matches, key=lambda row: (row["level"] == "high", row["notice_date"]), reverse=True)[:5]


def refresh_selection_sources(stock_codes):
    if not _RESEARCH_LOCK.acquire(blocking=False):
        raise ValueError("正在同步选股证据，稍后再试")
    try:
        now = china_now()
        codes = list(dict.fromkeys(stock_codes))
        industry_error = False
        with get_connection() as connection:
            latest = connection.execute("SELECT MAX(fetched_at) FROM stock_industry_memberships").fetchone()[0]
        if not latest or now - _time(latest) > timedelta(days=7):
            try:
                try:
                    source_rows = fetch_sina_industry_memberships(now.date().isoformat())
                    if not source_rows:
                        raise RuntimeError("no Sina industry data")
                except Exception:
                    source_rows = fetch_stock_industries()
                memberships = [row for row in source_rows if row["source_date"] and row["source_date"] <= now.date().isoformat()]
                if not memberships:
                    raise RuntimeError("no observable classification")
                with get_connection() as connection:
                    connection.executemany(
                        """
                        INSERT INTO stock_industry_memberships (stock_code, industry, classification, source_date, fetched_at)
                        VALUES (:stock_code, :industry, :classification, :source_date, :fetched_at)
                        ON CONFLICT(stock_code) DO UPDATE SET industry = excluded.industry,
                            classification = excluded.classification, source_date = excluded.source_date,
                            fetched_at = excluded.fetched_at
                        WHERE excluded.source_date >= stock_industry_memberships.source_date
                        """,
                        [{**row, "fetched_at": now.isoformat()} for row in memberships],
                    )
            except Exception:
                industry_error = True
        failed_codes = []
        notice_count = 0
        with ThreadPoolExecutor(max_workers=6) as executor:
            futures = {code: executor.submit(fetch_stock_notices, code, limit=30) for code in codes}
            for code, future in futures.items():
                try:
                    notices = future.result()
                except Exception:
                    failed_codes.append(code)
                    continue
                with get_connection() as connection:
                    connection.execute(
                        """
                        INSERT INTO paper_selection_notice_cache (stock_code, notices_json, fetched_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(stock_code) DO UPDATE SET notices_json = excluded.notices_json, fetched_at = excluded.fetched_at
                        """,
                        (code, json.dumps(notices, ensure_ascii=False), china_now().isoformat()),
                    )
                notice_count += 1
        with get_connection() as connection:
            coverage = connection.execute("SELECT COUNT(*) FROM stock_industry_memberships").fetchone()[0]
        return {"classified_stocks": coverage, "industry_error": industry_error,
                "notice_codes_updated": notice_count, "notice_codes_failed": failed_codes}
    finally:
        _RESEARCH_LOCK.release()


def load_selection_research(candidates, portfolio, trade_date, *, now=None):
    now = now if now is not None else china_now()
    with get_connection() as connection:
        membership = {
            row["stock_code"]: dict(row) for row in connection.execute("SELECT * FROM stock_industry_memberships")
            if row["industry"] not in _UNCLASSIFIED_INDUSTRIES
            and _time(row["fetched_at"]) <= now and row["source_date"] <= now.date().isoformat()
        }
        industry_returns = defaultdict(list)
        for row in connection.execute(
            """
            SELECT stock_code, change_pct FROM stock_market_snapshot
            WHERE market IN ('SH', 'SZ') AND substr(trade_time, 1, 10) = ? AND trade_time <= ?
              AND change_pct IS NOT NULL AND volume > 0
            """,
            (trade_date, now.strftime("%Y-%m-%d %H:%M:%S")),
        ):
            owner = membership.get(row["stock_code"])
            if owner:
                industry_returns[(owner["classification"], owner["industry"])].append(row["change_pct"])
        index = connection.execute(
            """
            SELECT change_pct, trade_time FROM market_index_snapshot
            WHERE lower(index_code) = 'sh000300' AND substr(trade_time, 1, 10) = ?
            """,
            (trade_date,),
        ).fetchone()
        index = dict(index) if index and _time(index["trade_time"]) <= now else {}
        notices = {
            row["stock_code"]: row for row in connection.execute("SELECT * FROM paper_selection_notice_cache")
            if _time(row["fetched_at"]) <= now
        }

    exposure = Counter()
    unclassified = 0.0
    for position in portfolio.get("positions") or []:
        value = float(position.get("market_value") or 0)
        owner = membership.get(position["stock_code"])
        if owner:
            exposure[(owner["classification"], owner["industry"])] += value
        else:
            unclassified += value
    assets = float((portfolio.get("account") or {}).get("total_assets") or 0)
    summary = {
        "classified_stocks": len(membership),
        "observed_at": now.isoformat(),
        "unclassified_position_pct": round(unclassified / assets * 100, 2) if assets else 0,
        "industry_positions": [
            {"classification": key[0], "industry": key[1], "weight_pct": round(value / assets * 100, 2)}
            for key, value in exposure.most_common()
        ] if assets else [],
    }
    evidence = {}
    for stock in candidates:
        code = stock["stock_code"]
        owner = membership.get(code, {})
        key = (owner.get("classification"), owner.get("industry"))
        changes = industry_returns.get(key, [])
        industry_change = round(sum(changes) / len(changes), 2) if len(changes) >= 3 else None
        stock_time = _time(stock.get("trade_time"))
        own_change = stock.get("change_pct") if stock_time and stock_time <= now and stock_time.date().isoformat() == trade_date else None
        index_change = index.get("change_pct")
        relative = round(own_change - index_change, 2) if own_change is not None and index_change is not None else None
        relative_sector = round(own_change - industry_change, 2) if own_change is not None and industry_change is not None else None

        cached = notices.get(code)
        matches = _classify_notices(json.loads(cached["notices_json"]), now) if cached else []
        notice_fresh = bool(cached and now - _time(cached["fetched_at"]) <= timedelta(hours=24))
        notice_status = (
            ("flagged" if matches else "checked") if notice_fresh else ("stale" if cached else "unchecked")
        )
        # The research score can change ranking, but it cannot bypass a strategy gate.
        score_delta = max(-4, min(4, industry_change or 0)) + max(-4, min(4, relative_sector if relative_sector is not None else relative or 0))
        evidence[code] = {
            "industry": owner.get("industry"), "classification": owner.get("classification"),
            "industry_source_date": owner.get("source_date"), "industry_change_pct": industry_change,
            "industry_sample_count": len(changes), "benchmark_change_pct": index_change,
            "benchmark_time": index.get("trade_time"), "relative_market_pp": relative,
            "relative_industry_pp": relative_sector,
            "industry_position_value": round(exposure[key], 2),
            "industry_position_pct": round(exposure[key] / assets * 100, 2) if assets and owner else None,
            "notice_status": notice_status, "notice_checked_at": cached["fetched_at"] if cached else None,
            "notice_matches": matches, "notice_hold": notice_fresh and any(row["level"] == "high" for row in matches),
            "score_delta": round(score_delta, 2),
        }
    return evidence, summary


def load_selection_review(account_id, run_id=None):
    cutoff = completed_calendar_cutoff().isoformat()
    with get_connection() as connection:
        runs = connection.execute(
            """
            SELECT id, created_at, strategy_context_json FROM ai_recommendation_runs
            WHERE account_id = ? AND json_extract(strategy_context_json, '$.selection_research.version') IS NOT NULL
            ORDER BY id DESC LIMIT 20
            """,
            (account_id,),
        ).fetchall()
        latest = runs[0] if runs and run_id is None else next((row for row in runs if row["id"] == run_id), None)
        if latest is None and run_id is not None:
            latest = connection.execute(
                """
                SELECT id, created_at, strategy_context_json FROM ai_recommendation_runs
                WHERE account_id = ? AND id = ?
                  AND json_extract(strategy_context_json, '$.selection_research.version') IS NOT NULL
                """,
                (account_id, run_id),
            ).fetchone()
        audit = []
        if latest:
            audit = [json.loads(row["details_json"]) for row in connection.execute(
                """
                SELECT details_json FROM ai_candidate_audit WHERE run_id = ?
                ORDER BY CASE action WHEN 'buy' THEN 0 WHEN 'watch' THEN 1 ELSE 2 END,
                         json_extract(details_json, '$.baseline_score') DESC, stock_code
                """,
                (latest["id"],),
            )]
        samples = connection.execute(
            """
            SELECT a.trade_date, a.stock_code, a.baseline_action, a.action
            FROM ai_candidate_audit a JOIN ai_recommendation_runs r ON r.id = a.run_id
            WHERE r.account_id = ? AND a.trade_date BETWEEN date(?, '-90 days') AND ?
              AND (a.baseline_action = 'buy' OR a.action = 'buy')
            ORDER BY a.trade_date, r.id
            """,
            (account_id, cutoff, cutoff),
        ).fetchall()
        cohorts = {"baseline": set(), "research": set()}
        for row in samples:
            key = (row["trade_date"], row["stock_code"])
            if row["baseline_action"] == "buy":
                cohorts["baseline"].add(key)
            if row["action"] == "buy":
                cohorts["research"].add(key)
        outcomes = {}
        windows = {}
        for start, code in set.union(*cohorts.values()):
            if start not in windows:
                windows[start] = [row[0] for row in connection.execute(
                    "SELECT trade_date FROM trade_calendar WHERE trade_status = 1 AND trade_date > ? AND trade_date <= ? ORDER BY trade_date LIMIT 5",
                    (start, cutoff),
                )]
            sessions = windows[start]
            if len(sessions) < 5:
                continue
            days = (date.fromisoformat(sessions[-1]) - date.fromisoformat(start)).days
            known_days = connection.execute(
                "SELECT COUNT(*) FROM trade_calendar WHERE trade_date > ? AND trade_date <= ?",
                (start, sessions[-1]),
            ).fetchone()[0]
            if known_days != days:
                continue
            bars = connection.execute(
                """
                SELECT trade_date, open, close, source FROM daily_bars
                WHERE stock_code = ? AND adjust_type = 1 AND k_type = 1
                  AND trade_date IN (?, ?, ?, ?, ?) AND source IN ('akshare', 'baostock', 'eastmoney', 'tencent')
                ORDER BY trade_date
                """,
                (code, *sessions),
            ).fetchall()
            if len(bars) == 5 and len({row["source"] for row in bars}) == 1:
                opening, closing = bars[0]["open"], bars[-1]["close"]
                if opening and opening > 0 and closing and closing > 0:
                    outcomes[(start, code)] = (closing / opening - 1) * 100
    comparison = {}
    for name, cohort in cohorts.items():
        realized = [outcomes[key] for key in cohort if key in outcomes]
        comparison[name] = {"signals": len(cohort), "observed": len(realized),
                            "avg_return_pct": round(sum(realized) / len(realized), 2) if realized else None}
    comparison["overlap"] = len(cohorts["baseline"] & cohorts["research"])
    return {
        "run_id": latest["id"] if latest else None,
        "runs": [{"id": row["id"], "created_at": row["created_at"]} for row in runs],
        "generated_at": latest["created_at"] if latest else None,
        "research": json.loads(latest["strategy_context_json"])["selection_research"] if latest else {},
        "candidates": audit,
        "comparison": comparison,
    }


def selection_refresh_codes(account_id):
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT stock_code, MIN(rank) AS rank FROM (
                SELECT stock_code, 0 AS rank FROM paper_positions WHERE account_id = ?
                UNION ALL
                SELECT stock_code, 1 AS rank FROM ai_candidate_audit
                WHERE run_id = (SELECT MAX(id) FROM ai_recommendation_runs WHERE account_id = ?)
                  AND (action IN ('buy', 'watch') OR baseline_action = 'buy')
                UNION ALL
                SELECT stock_code, 2 AS rank FROM watchlist WHERE is_active = 1
            )
            GROUP BY stock_code ORDER BY rank, stock_code LIMIT 20
            """,
            (account_id, account_id),
        ).fetchall()
    return [row["stock_code"] for row in rows]
