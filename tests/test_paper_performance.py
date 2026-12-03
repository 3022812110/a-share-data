from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ashare_data import db
from ashare_data.paper_performance import load_paper_performance


class PaperPerformanceTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(db, "DB_PATH", Path(directory) / "market.db"))
        db.init_db()
        self.now = datetime(2026, 12, 2, 16)
        with db.get_connection() as connection:
            connection.executemany(
                "INSERT INTO trade_calendar VALUES (?, ?, 0, '2026-12-02T08:00:00Z')",
                [("2026-11-27", 1), ("2026-11-28", 0), ("2026-11-29", 0),
                 ("2026-11-30", 1), ("2026-12-01", 1), ("2026-12-02", 1)],
            )
            connection.executemany(
                """
                INSERT INTO market_index_daily_bars (index_code, trade_date, close, source, fetched_at)
                VALUES ('SH000300', ?, ?, 'test', '2026-12-02T08:00:00Z')
                """,
                [("2026-11-27", 100), ("2026-11-30", 101), ("2026-12-01", 102), ("2026-12-02", 103)],
            )
            connection.executemany(
                """
                INSERT INTO paper_trades (account_id, stock_code, stock_name, side, quantity, price, amount,
                    total_fees, net_amount, realized_pnl, trade_time, created_at)
                VALUES ('default', '000001', '示例', ?, 100, ?, ?, ?, ?, ?, ?, '2026-12-02T08:00:00Z')
                """,
                [("buy", 10, 1000, 5, 1005, 0, "2026-11-30 10:00:00"),
                 ("sell", 11, 1100, 5, 1095, 90, "2026-12-02 10:00:00")],
            )
            connection.executemany(
                """
                INSERT INTO daily_bars (
                    stock_code, trade_time, trade_date, open, close, high, low, source, adjust_type, k_type, fetched_at
                ) VALUES ('000001', ?, ?, ?, ?, ?, ?, 'test', ?, 1, '2026-12-02T08:00:00Z')
                """,
                [("2026-11-30 15:00:00", "2026-11-30", 10, 10, 10, 10, 0),
                 ("2026-12-01 15:00:00", "2026-12-01", 9, 9, 9, 9, 0)],
            )

    def test_rebuilds_daily_net_value_and_aligned_benchmark_from_ledger(self):
        data = load_paper_performance(now=self.now)
        self.assertEqual([row["total_assets"] for row in data["series"]], [19995, 19895, 20090])
        self.assertEqual(data["account"]["anchor_date"], "2026-11-27")
        self.assertEqual(data["account"]["return_pct"], 0.45)
        self.assertEqual(data["account"]["max_drawdown_pct"], -0.525)
        self.assertEqual(data["benchmark"]["return_pct"], 3)
        self.assertEqual(data["benchmark"]["excess_pp"], -2.55)
        self.assertEqual(data["account"]["total_fees"], 10)
        self.assertEqual(data["closed_positions"][0]["contribution_pct"], 100)
        self.assertEqual(data["closed_positions"][0]["entry_regime"], "未知")

    def test_keeps_missing_mark_empty_and_excludes_unfinished_session(self):
        with db.get_connection() as connection:
            connection.execute("UPDATE daily_bars SET adjust_type = 1 WHERE trade_date = '2026-12-01'")
        data = load_paper_performance(now=self.now.replace(hour=14))
        self.assertEqual(data["account"]["end_date"], "2026-12-01")
        self.assertIsNone(data["series"][-1]["total_assets"])
        self.assertEqual(data["series"][-1]["missing_stock_codes"], ["000001"])
        self.assertTrue(data["account"]["drawdown_is_partial"])
        self.assertIsNone(data["benchmark"]["excess_pp"])

    def test_partitions_execution_rules_and_counts_only_finished_orders_in_fill_rate(self):
        with db.get_connection() as connection:
            connection.executemany(
                """
                INSERT INTO paper_limit_orders (account_id, request_id, stock_code, stock_name, side, quantity,
                    limit_price, status, submitted_at, trade_date, updated_at, last_reason, fill_trade_id,
                    note, plan_json, matching_rule)
                VALUES ('default', ?, '000001', '示例', 'sell', 100, 11, ?, '2026-12-02 09:30:00',
                        '2026-12-02', '2026-12-02 10:00:00', '', ?, '', '{}', 'book-v1')
                """,
                [("a", "filled", 2), ("b", "expired", None), ("c", "pending", None)],
            )
        result = load_paper_performance(now=self.now)
        self.assertEqual(result["closed_positions"][0]["matching_rule"], "mixed")
        self.assertEqual({row["group"]: row["closed_count"] for row in result["by_execution"]},
                         {"instant": 0, "book-v1": 0, "mixed": 1})
        self.assertEqual(result["orders"][0]["pending"], 1)
        self.assertEqual(result["orders"][0]["fill_rate_pct"], 50)

    def test_adds_matching_rule_to_early_order_schema(self):
        with db.get_connection() as connection:
            connection.execute("ALTER TABLE paper_limit_orders DROP COLUMN matching_rule")
            connection.execute(
                """
                INSERT INTO paper_limit_orders (account_id, request_id, stock_code, stock_name, side, quantity,
                    limit_price, status, submitted_at, trade_date, updated_at, last_reason, note, plan_json)
                VALUES ('default', 'old', '000001', '示例', 'buy', 100, 10, 'pending', '2026-12-02 09:30:00',
                        '2026-12-02', '2026-12-02 09:30:00', '', '', '{}')
                """
            )
        db.init_db()
        result = load_paper_performance(now=self.now)
        self.assertEqual(result["orders"][0]["matching_rule"], "book-v1")
        self.assertEqual(result["orders"][0]["pending"], 1)
