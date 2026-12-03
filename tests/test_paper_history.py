from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ashare_data import db, paper_history
from ashare_data.sync import upsert_daily_bar_rows


def candle(day, *, source="fixture", close=10, adjustment=0):
    return {
        "stock_code": "000001", "trade_date": day, "trade_time": f"{day} 15:00:00",
        "open": 10, "close": close, "high": 11, "low": 9, "volume": 100, "amount": 1000,
        "change": None, "change_pct": None, "pre_close": None, "turnover_ratio": None,
        "source": source, "adjust_type": adjustment, "k_type": 1, "fetched_at": "2026-12-02T08:00:00Z",
    }


class PaperHistoryCoverageTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(db, "DB_PATH", Path(directory) / "market.db"))
        self.now = datetime(2026, 12, 2, 16)
        self.enterContext(patch.object(paper_history, "china_now", return_value=self.now))
        db.init_db()
        with db.get_connection() as connection:
            connection.executemany(
                "INSERT INTO trade_calendar VALUES (?, ?, 0, '2026-12-02T08:00:00Z')",
                [("2026-11-27", 1), ("2026-11-28", 0), ("2026-11-29", 0),
                 ("2026-11-30", 1), ("2026-12-01", 1), ("2026-12-02", 1)],
            )
            connection.executemany(
                """
                INSERT INTO paper_trades (account_id, stock_code, stock_name, side, quantity, price, amount, trade_time, created_at)
                VALUES ('default', '000001', '示例', ?, 100, 10, 1000, ?, '2026-12-02T08:00:00Z')
                """,
                [("buy", "2026-11-27 10:00:00"), ("sell", "2026-11-30 10:00:00"),
                 ("buy", "2026-12-02 10:00:00")],
            )
        upsert_daily_bar_rows([
            candle("2026-11-27"),
            candle("2026-11-30", adjustment=1),
            candle("2026-12-02", close=0),
        ])

    def test_ignores_nonholding_days_holidays_and_incomplete_current_day(self):
        result = paper_history.load_paper_history_coverage()["items"][0]
        self.assertEqual(result["expected_days"], 3)
        self.assertEqual(result["covered_days"], 1)
        self.assertEqual(result["missing_dates"], ["2026-11-30"])
        self.assertEqual(result["invalid_dates"], ["2026-12-02"])
        self.assertEqual(result["calendar_missing_dates"], [])
        during = paper_history.load_paper_history_coverage(now=self.now.replace(hour=10))["items"][0]
        self.assertEqual(during["expected_days"], 2)
        self.assertEqual(during["invalid_dates"], [])

    def test_retry_secondary_provider_preserves_valid_rows_and_adjustment(self):
        first = [candle("2026-11-27", source="overwrite"), candle("2026-11-30", source="provider-a")]
        fallback = [candle("2026-12-02", source="provider-b")]
        with patch.object(paper_history, "_repair_sources", return_value=iter([
            ("provider-a", lambda: first), ("provider-b", lambda: fallback),
        ])):
            result = paper_history.backfill_paper_history("000001")
        self.assertEqual(result["filled_days"], 2)
        row = result["coverage"]["items"][0]
        self.assertEqual(row["covered_days"], 3)
        self.assertEqual(row["sources"], ["fixture", "provider-a", "provider-b"])
        with db.get_connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM daily_bars WHERE adjust_type = 1").fetchone()[0], 1)

    def test_calendar_gap_stays_separate_from_missing_kline(self):
        with db.get_connection() as connection:
            connection.execute("DELETE FROM trade_calendar WHERE trade_date = '2026-11-30'")
        result = paper_history.load_paper_history_coverage()["items"][0]
        self.assertEqual(result["calendar_missing_dates"], ["2026-11-30"])
        self.assertEqual(result["missing_dates"], [])
