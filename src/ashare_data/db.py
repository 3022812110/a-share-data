from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from collections.abc import Iterator
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = DATA_DIR / "market.db"


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA synchronous=NORMAL")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def init_db() -> None:
    with get_connection() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS trade_calendar (
                trade_date TEXT PRIMARY KEY,
                trade_status INTEGER NOT NULL,
                day_week INTEGER NOT NULL,
                fetched_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS daily_bars (
                stock_code TEXT NOT NULL,
                trade_time TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                open REAL,
                close REAL,
                high REAL,
                low REAL,
                volume REAL,
                amount REAL,
                change_pct REAL,
                change REAL,
                turnover_ratio REAL,
                pre_close REAL,
                source TEXT NOT NULL DEFAULT 'adata',
                adjust_type INTEGER NOT NULL,
                k_type INTEGER NOT NULL,
                fetched_at TEXT NOT NULL,
                PRIMARY KEY (stock_code, trade_date, adjust_type, k_type)
            );

            CREATE INDEX IF NOT EXISTS idx_daily_bars_stock_date
            ON daily_bars (stock_code, trade_date DESC);

            CREATE TABLE IF NOT EXISTS watchlist (
                stock_code TEXT PRIMARY KEY,
                display_name TEXT,
                notes TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_synced_at TEXT,
                is_active INTEGER NOT NULL DEFAULT 1,
                origin TEXT NOT NULL DEFAULT 'user'
            );

            CREATE TABLE IF NOT EXISTS stock_catalog (
                stock_code TEXT PRIMARY KEY,
                stock_name TEXT NOT NULL,
                source TEXT NOT NULL,
                market TEXT,
                group_name TEXT,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS realtime_quotes (
                stock_code TEXT PRIMARY KEY,
                stock_name TEXT,
                price REAL,
                change_amount REAL,
                change_pct REAL,
                volume REAL,
                amount REAL,
                source TEXT NOT NULL,
                trade_time TEXT NOT NULL,
                fetched_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS stock_market_snapshot (
                stock_code TEXT PRIMARY KEY,
                market TEXT,
                stock_name TEXT NOT NULL,
                price REAL,
                change_amount REAL,
                change_pct REAL,
                turnover_ratio REAL,
                volume_ratio REAL,
                pe_ratio REAL,
                pb_ratio REAL,
                amplitude REAL,
                open REAL,
                high REAL,
                low REAL,
                pre_close REAL,
                volume REAL,
                amount REAL,
                circulating_market_value REAL,
                total_market_value REAL,
                source TEXT NOT NULL,
                trade_time TEXT NOT NULL,
                fetched_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_stock_market_snapshot_change_pct
            ON stock_market_snapshot (change_pct DESC, stock_code ASC);

            CREATE TABLE IF NOT EXISTS market_index_snapshot (
                index_code TEXT PRIMARY KEY,
                index_name TEXT NOT NULL,
                price REAL,
                change_amount REAL,
                change_pct REAL,
                open REAL,
                high REAL,
                low REAL,
                pre_close REAL,
                volume REAL,
                amount REAL,
                source TEXT NOT NULL,
                trade_time TEXT NOT NULL,
                fetched_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS market_index_daily_bars (
                index_code TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                open REAL,
                close REAL,
                high REAL,
                low REAL,
                volume REAL,
                amount REAL,
                source TEXT NOT NULL,
                fetched_at TEXT NOT NULL,
                PRIMARY KEY (index_code, trade_date)
            );

            CREATE INDEX IF NOT EXISTS idx_market_index_daily_bars_code_date
            ON market_index_daily_bars (index_code, trade_date DESC);

            CREATE TABLE IF NOT EXISTS market_overview_cache (
                cache_key TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                source TEXT NOT NULL,
                fetched_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS stock_profile_cache (
                stock_code TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                source TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS paper_accounts (
                account_id TEXT PRIMARY KEY,
                account_name TEXT NOT NULL,
                initial_cash REAL NOT NULL,
                cash_balance REAL NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS paper_positions (
                account_id TEXT NOT NULL,
                stock_code TEXT NOT NULL,
                stock_name TEXT,
                market TEXT,
                quantity INTEGER NOT NULL,
                avg_cost REAL NOT NULL,
                opened_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (account_id, stock_code)
            );

            CREATE TABLE IF NOT EXISTS paper_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id TEXT NOT NULL,
                stock_code TEXT NOT NULL,
                stock_name TEXT,
                market TEXT,
                plan_id INTEGER,
                side TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                quoted_price REAL,
                price REAL NOT NULL,
                amount REAL NOT NULL,
                gross_amount REAL,
                commission_fee REAL NOT NULL DEFAULT 0,
                stamp_duty_fee REAL NOT NULL DEFAULT 0,
                transfer_fee REAL NOT NULL DEFAULT 0,
                slippage_rate REAL NOT NULL DEFAULT 0,
                total_fees REAL NOT NULL DEFAULT 0,
                net_amount REAL,
                realized_pnl REAL NOT NULL DEFAULT 0,
                note TEXT,
                trade_time TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_paper_trades_account_time
            ON paper_trades (account_id, trade_time DESC, id DESC);

            CREATE TABLE IF NOT EXISTS paper_position_lots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id TEXT NOT NULL,
                stock_code TEXT NOT NULL,
                stock_name TEXT,
                market TEXT,
                trade_date TEXT NOT NULL,
                trade_time TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                remaining_quantity INTEGER NOT NULL,
                cost_price REAL NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_paper_position_lots_account_code
            ON paper_position_lots (account_id, stock_code, trade_date ASC, id ASC);

            CREATE TABLE IF NOT EXISTS paper_trade_plans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id TEXT NOT NULL,
                stock_code TEXT NOT NULL,
                stock_name TEXT,
                market TEXT,
                status TEXT NOT NULL DEFAULT 'open',
                opened_trade_id INTEGER,
                closed_trade_id INTEGER,
                entry_reason TEXT,
                planned_holding_days INTEGER,
                stop_loss_price REAL,
                take_profit_price REAL,
                invalidation_condition TEXT,
                plan_note TEXT,
                exit_reason TEXT,
                review_rating TEXT,
                review_summary TEXT,
                lessons_learned TEXT,
                opened_at TEXT NOT NULL,
                closed_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_paper_trade_plans_account_status
            ON paper_trade_plans (account_id, status, updated_at DESC, id DESC);

            CREATE TABLE IF NOT EXISTS paper_position_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id TEXT NOT NULL,
                stock_code TEXT NOT NULL,
                stock_name TEXT,
                plan_id INTEGER,
                event_type TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                details_json TEXT NOT NULL,
                risk_key TEXT,
                UNIQUE (account_id, stock_code, risk_key)
            );

            CREATE INDEX IF NOT EXISTS idx_paper_position_events_account_time
                ON paper_position_events(account_id, occurred_at DESC, id DESC);

            CREATE TABLE IF NOT EXISTS paper_limit_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id TEXT NOT NULL,
                request_id TEXT NOT NULL,
                stock_code TEXT NOT NULL,
                stock_name TEXT NOT NULL,
                market TEXT,
                side TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
                quantity INTEGER NOT NULL,
                limit_price REAL NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('pending', 'filled', 'cancelled', 'expired')),
                submitted_at TEXT NOT NULL,
                signal_time TEXT,
                trade_date TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_reason TEXT NOT NULL,
                quote_time TEXT,
                quote_price REAL,
                fill_price REAL,
                fill_trade_id INTEGER UNIQUE REFERENCES paper_trades(id),
                note TEXT NOT NULL,
                plan_json TEXT NOT NULL,
                matching_rule TEXT NOT NULL,
                UNIQUE (account_id, request_id)
            );

            CREATE INDEX IF NOT EXISTS idx_paper_limit_orders_pending
                ON paper_limit_orders(status, trade_date, id);

            CREATE TABLE IF NOT EXISTS ai_trade_decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id TEXT NOT NULL,
                stock_code TEXT NOT NULL,
                stock_name TEXT,
                action TEXT NOT NULL,
                summary TEXT,
                entry_reason TEXT,
                planned_holding_days INTEGER,
                buy_price REAL,
                stop_loss_price REAL,
                take_profit_price REAL,
                invalidation_condition TEXT,
                plan_note TEXT,
                quantity INTEGER,
                position_size_pct REAL,
                confidence TEXT,
                risk_level TEXT,
                reasoning_json TEXT,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                raw_response TEXT,
                status TEXT NOT NULL DEFAULT 'generated',
                applied_plan_id INTEGER,
                executed_trade_id INTEGER,
                exit_reason TEXT,
                review_rating TEXT,
                review_summary TEXT,
                lessons_learned TEXT,
                reviewed_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_ai_trade_decisions_account_created
            ON ai_trade_decisions (account_id, created_at DESC, id DESC);

            CREATE INDEX IF NOT EXISTS idx_ai_trade_decisions_stock_created
            ON ai_trade_decisions (stock_code, created_at DESC, id DESC);

            CREATE TABLE IF NOT EXISTS ai_recommendation_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id TEXT NOT NULL,
                policy_version TEXT NOT NULL,
                account_snapshot_json TEXT NOT NULL,
                market_context_json TEXT NOT NULL,
                topic_context_json TEXT NOT NULL,
                strategy_context_json TEXT NOT NULL DEFAULT '{}',
                recommendations_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_ai_recommendation_runs_account_created
            ON ai_recommendation_runs (account_id, created_at DESC, id DESC);

            CREATE TABLE IF NOT EXISTS stock_industry_memberships (
                stock_code TEXT PRIMARY KEY,
                industry TEXT NOT NULL,
                classification TEXT NOT NULL,
                source_date TEXT NOT NULL,
                fetched_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS paper_selection_notice_cache (
                stock_code TEXT PRIMARY KEY,
                notices_json TEXT NOT NULL,
                fetched_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ai_candidate_audit (
                run_id INTEGER NOT NULL REFERENCES ai_recommendation_runs(id),
                stock_code TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                baseline_action TEXT NOT NULL,
                action TEXT NOT NULL,
                details_json TEXT NOT NULL,
                PRIMARY KEY (run_id, stock_code)
            );

            CREATE INDEX IF NOT EXISTS idx_ai_candidate_audit_trade_date
                ON ai_candidate_audit(trade_date, stock_code);

            CREATE TABLE IF NOT EXISTS ai_recommendation_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER NOT NULL,
                account_id TEXT NOT NULL,
                stock_code TEXT NOT NULL,
                stock_name TEXT,
                recommendation_date TEXT NOT NULL,
                base_price REAL NOT NULL,
                score REAL,
                market_regime TEXT,
                policy_version TEXT NOT NULL,
                metrics_json TEXT NOT NULL DEFAULT '{}',
                evaluated_trade_days INTEGER NOT NULL DEFAULT 0,
                latest_evaluated_date TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(run_id, stock_code)
            );

            CREATE INDEX IF NOT EXISTS idx_ai_recommendation_items_account_date
            ON ai_recommendation_items (account_id, recommendation_date DESC, id DESC);

            CREATE INDEX IF NOT EXISTS idx_ai_recommendation_items_pending
            ON ai_recommendation_items (evaluated_trade_days, recommendation_date, stock_code);

            CREATE TABLE IF NOT EXISTS paper_account_snapshots (
                account_id TEXT NOT NULL,
                snapshot_date TEXT NOT NULL,
                total_assets REAL NOT NULL,
                cash_balance REAL NOT NULL,
                market_value REAL NOT NULL,
                daily_pnl REAL NOT NULL DEFAULT 0,
                total_return_pct REAL NOT NULL DEFAULT 0,
                fetched_at TEXT NOT NULL,
                PRIMARY KEY (account_id, snapshot_date)
            );

            CREATE INDEX IF NOT EXISTS idx_paper_account_snapshots_account_date
            ON paper_account_snapshots (account_id, snapshot_date DESC);

            CREATE TABLE IF NOT EXISTS strategy_experiment_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                stock_code TEXT NOT NULL,
                data_start_date TEXT NOT NULL,
                data_end_date TEXT NOT NULL,
                split_date TEXT,
                result_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_strategy_experiment_runs_stock_created
            ON strategy_experiment_runs (stock_code, created_at DESC, id DESC);

            CREATE TABLE IF NOT EXISTS strategy_stability_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                universe_json TEXT NOT NULL,
                result_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_strategy_stability_runs_created
            ON strategy_stability_runs (created_at DESC, id DESC);

            CREATE TABLE IF NOT EXISTS strategy_candidate_validations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                stock_code TEXT NOT NULL,
                data_end_date TEXT,
                status TEXT NOT NULL,
                result_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_strategy_candidate_validations_stock_created
            ON strategy_candidate_validations (stock_code, created_at DESC, id DESC);

            CREATE TABLE IF NOT EXISTS screening_chat_sessions (
                context_key TEXT PRIMARY KEY,
                summary_json TEXT NOT NULL,
                messages_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_screening_chat_sessions_updated
            ON screening_chat_sessions (updated_at DESC, context_key ASC);

            CREATE TABLE IF NOT EXISTS stock_change_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_key TEXT NOT NULL UNIQUE,
                trade_date TEXT NOT NULL,
                event_time TEXT NOT NULL,
                stock_code TEXT NOT NULL,
                stock_name TEXT,
                market_code INTEGER,
                change_type INTEGER NOT NULL,
                type_name TEXT NOT NULL,
                direction TEXT NOT NULL,
                price REAL,
                change_pct REAL,
                volume REAL,
                amount REAL,
                raw_info TEXT,
                source TEXT NOT NULL DEFAULT 'eastmoney',
                fetched_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_stock_change_events_date_time
            ON stock_change_events (trade_date DESC, event_time DESC, id DESC);

            CREATE INDEX IF NOT EXISTS idx_stock_change_events_stock_date
            ON stock_change_events (stock_code, trade_date DESC, event_time DESC);

            CREATE INDEX IF NOT EXISTS idx_stock_change_events_type_date
            ON stock_change_events (change_type, trade_date DESC, event_time DESC);

            CREATE INDEX IF NOT EXISTS idx_stock_change_events_direction_date
            ON stock_change_events (direction, trade_date DESC, event_time DESC);
            """
        )
        book_columns = {
            "best_bid": "REAL", "best_ask": "REAL", "bid_lots": "REAL", "ask_lots": "REAL",
            "book_time": "TEXT", "limit_up_price": "REAL", "limit_down_price": "REAL",
        }
        snapshot_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(stock_market_snapshot)")
        }
        order_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(paper_limit_orders)")
        }
        if book_columns.keys() - snapshot_columns or {"signal_time", "matching_rule"} - order_columns:
            connection.execute("BEGIN IMMEDIATE")
            snapshot_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(stock_market_snapshot)")
            }
            for name, column_type in book_columns.items():
                if name not in snapshot_columns:
                    connection.execute(f"ALTER TABLE stock_market_snapshot ADD COLUMN {name} {column_type}")
            order_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(paper_limit_orders)")
            }
            if "signal_time" not in order_columns:
                connection.execute("ALTER TABLE paper_limit_orders ADD COLUMN signal_time TEXT")
            if "matching_rule" not in order_columns:
                connection.execute("ALTER TABLE paper_limit_orders ADD COLUMN matching_rule TEXT NOT NULL DEFAULT 'book-v1'")
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(daily_bars)").fetchall()
        }
        if "source" not in columns:
            connection.execute(
                "ALTER TABLE daily_bars ADD COLUMN source TEXT NOT NULL DEFAULT 'adata'"
            )
        watchlist_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(watchlist)").fetchall()
        }
        if "last_synced_at" not in watchlist_columns:
            connection.execute(
                "ALTER TABLE watchlist ADD COLUMN last_synced_at TEXT"
            )
        if "buy_price" not in watchlist_columns:
            connection.execute(
                "ALTER TABLE watchlist ADD COLUMN buy_price REAL"
            )
        if "take_profit_price" not in watchlist_columns:
            connection.execute(
                "ALTER TABLE watchlist ADD COLUMN take_profit_price REAL"
            )
        if "stop_loss_price" not in watchlist_columns:
            connection.execute(
                "ALTER TABLE watchlist ADD COLUMN stop_loss_price REAL"
            )
        if "is_active" not in watchlist_columns:
            connection.execute(
                "ALTER TABLE watchlist ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1"
            )
        if "origin" not in watchlist_columns:
            connection.execute(
                "ALTER TABLE watchlist ADD COLUMN origin TEXT NOT NULL DEFAULT 'user'"
            )
        if "default_trade_quantity" not in watchlist_columns:
            connection.execute(
                "ALTER TABLE watchlist ADD COLUMN default_trade_quantity INTEGER NOT NULL DEFAULT 100"
            )
        paper_trade_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(paper_trades)").fetchall()
        }
        if "plan_id" not in paper_trade_columns:
            connection.execute(
                "ALTER TABLE paper_trades ADD COLUMN plan_id INTEGER"
            )
        for column_name, column_sql in (
            ("quoted_price", "ALTER TABLE paper_trades ADD COLUMN quoted_price REAL"),
            ("gross_amount", "ALTER TABLE paper_trades ADD COLUMN gross_amount REAL"),
            ("commission_fee", "ALTER TABLE paper_trades ADD COLUMN commission_fee REAL NOT NULL DEFAULT 0"),
            ("stamp_duty_fee", "ALTER TABLE paper_trades ADD COLUMN stamp_duty_fee REAL NOT NULL DEFAULT 0"),
            ("transfer_fee", "ALTER TABLE paper_trades ADD COLUMN transfer_fee REAL NOT NULL DEFAULT 0"),
            ("slippage_rate", "ALTER TABLE paper_trades ADD COLUMN slippage_rate REAL NOT NULL DEFAULT 0"),
            ("total_fees", "ALTER TABLE paper_trades ADD COLUMN total_fees REAL NOT NULL DEFAULT 0"),
            ("net_amount", "ALTER TABLE paper_trades ADD COLUMN net_amount REAL"),
        ):
            if column_name not in paper_trade_columns:
                connection.execute(column_sql)
        ai_trade_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(ai_trade_decisions)").fetchall()
        }
        for column_name, column_sql in (
            ("exit_reason", "ALTER TABLE ai_trade_decisions ADD COLUMN exit_reason TEXT"),
            ("review_rating", "ALTER TABLE ai_trade_decisions ADD COLUMN review_rating TEXT"),
            ("review_summary", "ALTER TABLE ai_trade_decisions ADD COLUMN review_summary TEXT"),
            ("lessons_learned", "ALTER TABLE ai_trade_decisions ADD COLUMN lessons_learned TEXT"),
            ("reviewed_at", "ALTER TABLE ai_trade_decisions ADD COLUMN reviewed_at TEXT"),
            ("context_snapshot_json", "ALTER TABLE ai_trade_decisions ADD COLUMN context_snapshot_json TEXT"),
        ):
            if column_name not in ai_trade_columns:
                connection.execute(column_sql)
        recommendation_run_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(ai_recommendation_runs)").fetchall()
        }
        if "strategy_context_json" not in recommendation_run_columns:
            connection.execute(
                "ALTER TABLE ai_recommendation_runs ADD COLUMN strategy_context_json TEXT NOT NULL DEFAULT '{}'"
            )
        connection.execute(
            """
            UPDATE watchlist
            SET is_active = 0,
                origin = 'imported'
            WHERE notes IN ('Imported from python-vue-stock', 'Imported candidate')
            """
        )

        stock_catalog_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(stock_catalog)").fetchall()
        }
        if "market" not in stock_catalog_columns:
            connection.execute(
                "ALTER TABLE stock_catalog ADD COLUMN market TEXT"
            )
        account_exists = connection.execute(
            "SELECT 1 FROM paper_accounts WHERE account_id = 'default' LIMIT 1"
        ).fetchone()
        if not account_exists:
            connection.execute(
                """
                INSERT INTO paper_accounts (
                    account_id, account_name, initial_cash, cash_balance, created_at, updated_at
                )
                VALUES ('default', 'AI 模拟账户', 20000, 20000, datetime('now'), datetime('now'))
                """
            )
        connection.execute(
            """
            INSERT INTO paper_position_lots (
                account_id, stock_code, stock_name, market,
                trade_date, trade_time, quantity, remaining_quantity,
                cost_price, created_at, updated_at
            )
            SELECT
                p.account_id,
                p.stock_code,
                p.stock_name,
                p.market,
                substr(p.opened_at, 1, 10),
                p.opened_at,
                p.quantity,
                p.quantity,
                p.avg_cost,
                p.opened_at,
                p.updated_at
            FROM paper_positions p
            WHERE NOT EXISTS (
                SELECT 1
                FROM paper_position_lots l
                WHERE l.account_id = p.account_id
                  AND l.stock_code = p.stock_code
                  AND l.remaining_quantity > 0
            )
            """
        )
