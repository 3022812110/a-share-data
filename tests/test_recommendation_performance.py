from __future__ import annotations

import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ashare_data import db

from ashare_data.recommendation_performance import _calibration_summary, calculate_forward_metrics, load_recommendation_performance, register_recommendation_items


class RecommendationPerformanceTest(TestCase):
    def test_calculates_forward_return_and_price_excursions(self):
        bars = [
            {"trade_date": "2026-07-20", "close": 11, "high": 11.5, "low": 9.5},
            {"trade_date": "2026-07-21", "close": 10.5, "high": 11.2, "low": 10},
            {"trade_date": "2026-07-22", "close": 12, "high": 12.5, "low": 10.2},
        ]

        metrics = calculate_forward_metrics(10, bars)

        self.assertEqual(metrics["1"]["return_pct"], 10)
        self.assertEqual(metrics["1"]["max_adverse_pct"], -5)
        self.assertEqual(metrics["3"]["return_pct"], 20)
        self.assertEqual(metrics["3"]["max_favorable_pct"], 25)

    def test_only_returns_horizons_with_enough_trading_days(self):
        bars = [{"trade_date": "2026-07-20", "close": 10.2, "high": 10.3, "low": 9.9}]

        metrics = calculate_forward_metrics(10, bars)

        self.assertIn("1", metrics)
        self.assertNotIn("3", metrics)

    def test_refresh_reads_sqlite_rows_and_persists_metrics(self):
        with TemporaryDirectory() as directory, patch.object(db, "DB_PATH", Path(directory) / "market.db"):
            db.init_db()
            with db.get_connection() as connection:
                register_recommendation_items(
                    connection, run_id=1, account_id="default", policy_version="test",
                    market_context={}, created_at="2026-07-17T07:00:00Z",
                    recommendations=[{"stock_code": "000001", "price": 10, "recommended_quantity": 100}],
                )
                connection.execute(
                    """
                    INSERT INTO daily_bars (
                        stock_code, trade_time, trade_date, close, high, low, source,
                        adjust_type, k_type, fetched_at
                    ) VALUES ('000001', '2026-07-20 15:00:00', '2026-07-20', 11, 12, 9,
                              'test', 1, 1, '2026-07-20T07:00:00Z')
                    """
                )
            result = load_recommendation_performance()
            stored = load_recommendation_performance(refresh=False)

        self.assertEqual(result["horizons"]["1"]["sample_count"], 1)
        self.assertEqual(stored["items"][0]["metrics"]["1"]["return_pct"], 10)

    def test_calibration_waits_for_twenty_five_day_samples(self):
        result = _calibration_summary({"sample_count": 19, "win_rate_pct": 80, "avg_return_pct": 10})

        self.assertEqual(result["status"], "collecting")

    def test_calibration_distinguishes_stable_and_tighten(self):
        stable = _calibration_summary({"sample_count": 20, "win_rate_pct": 60, "avg_return_pct": 2})
        tighten = _calibration_summary({"sample_count": 20, "win_rate_pct": 40, "avg_return_pct": -1})

        self.assertEqual(stable["status"], "stable")
        self.assertEqual(tighten["status"], "tighten")

    def test_registers_each_recommendation_as_a_trackable_item(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.execute(
            """
            CREATE TABLE ai_recommendation_items (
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
            )
            """
        )

        count = register_recommendation_items(
            connection,
            run_id=1,
            account_id="default",
            policy_version="test.v1",
            market_context={"latest_trade_time": "2026-07-17 15:00:00", "regime": "震荡"},
            recommendations=[
                {
                    "stock_code": "000001",
                    "stock_name": "示例",
                    "action": "buy",
                    "recommended_quantity": 100,
                    "price": 10,
                    "score": 88,
                }
            ],
            created_at="2026-07-17T07:00:00Z",
        )
        row = connection.execute("SELECT * FROM ai_recommendation_items").fetchone()
        connection.close()

        self.assertEqual(count, 1)
        self.assertEqual(row["recommendation_date"], "2026-07-17")
        self.assertEqual(row["base_price"], 10)

    def test_does_not_track_watch_candidates_as_buy_recommendations(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.execute(
            """
            CREATE TABLE ai_recommendation_items (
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
            )
            """
        )

        count = register_recommendation_items(
            connection,
            run_id=2,
            account_id="default",
            policy_version="test.v1",
            market_context={"latest_trade_time": "2026-07-17 15:00:00", "regime": "震荡"},
            recommendations=[
                {
                    "stock_code": "000002",
                    "stock_name": "观察示例",
                    "action": "watch",
                    "recommended_quantity": 0,
                    "price": 10,
                    "score": 80,
                }
            ],
            created_at="2026-07-17T07:00:00Z",
        )
        stored_count = connection.execute("SELECT COUNT(*) FROM ai_recommendation_items").fetchone()[0]
        connection.close()

        self.assertEqual(count, 0)
        self.assertEqual(stored_count, 0)
