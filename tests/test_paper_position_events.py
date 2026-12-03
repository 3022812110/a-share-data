from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ashare_data import db, paper_monitor, paper_trading


class PaperPositionEventsTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(db, "DB_PATH", Path(directory) / "market.db"))
        self.market_date = self.enterContext(patch.object(
            paper_trading, "expected_latest_trade_date", return_value=date(2026, 7, 17),
        ))
        self.market_status = self.enterContext(patch.object(
            paper_trading, "require_a_share_market_open", return_value={"trade_date": "2026-07-17"},
        ))
        self.trade_time = self.enterContext(patch.object(
            paper_trading, "china_now_str", return_value="2026-07-17 10:00:00",
        ))
        self.timestamp = self.enterContext(patch.object(
            paper_trading, "_utc_now_str", return_value="2026-07-17T02:00:00Z",
        ))
        self.market_context = self.enterContext(patch.object(
            paper_trading, "load_market_risk_context", return_value={"trade_gate": {
                "allow_new_positions": True, "max_single_position_pct": 12, "max_total_position_pct": 60,
            }},
        ))
        db.init_db()
        with db.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO stock_market_snapshot (stock_code, stock_name, market, price, source, trade_time, fetched_at)
                VALUES ('000001', '示例', 'SZ', 10, 'test', '2026-07-17 10:00:00', '2026-07-17T02:00:00Z')
                """
            )
            connection.executemany(
                "INSERT INTO trade_calendar VALUES (?, ?, 0, '2026-07-17T02:00:00Z')",
                [("2026-07-17", 1), ("2026-07-18", 0), ("2026-07-19", 0), ("2026-07-20", 1)],
            )

    def _buy(self, **plan):
        return paper_trading.execute_paper_order(
            stock_code="000001", side="buy", quantity=100, plan=plan,
        )["portfolio"]

    def _next_session(self, price, quote_time="2026-07-20 10:00:00"):
        self.market_date.return_value = date(2026, 7, 20)
        self.market_status.return_value = {"trade_date": "2026-07-20"}
        self.trade_time.return_value = "2026-07-20 10:01:00"
        self.timestamp.return_value = "2026-07-20T02:00:00Z"
        with db.get_connection() as connection:
            connection.execute("UPDATE stock_market_snapshot SET price = ?, trade_time = ?", (price, quote_time))

    def test_records_fills_and_changed_plan_once_then_retains_history_after_sell(self):
        bought = self._buy(entry_reason="趋势延续", stop_loss_price=9)
        self.assertEqual({event["event_type"] for event in bought["position_events"]}, {"buy", "plan_created"})
        paper_trading.upsert_trade_plan(stock_code="000001", stop_loss_price=9.5)
        paper_trading.upsert_trade_plan(stock_code="000001", stop_loss_price=9.5)

        self._next_session(9)
        paper_trading.get_paper_portfolio()
        portfolio = paper_trading.execute_paper_order(stock_code="000001", side="sell", quantity=100)["portfolio"]
        changes = [event for event in portfolio["position_events"] if event["event_type"] == "plan_updated"]
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0]["details"]["changes"]["stop_loss_price"], {"before": 9, "after": 9.5})
        self.assertEqual(portfolio["positions"], [])
        self.assertEqual(portfolio["active_position_risks"], [])
        self.assertIn("sell", {event["event_type"] for event in portfolio["position_events"]})
        self.assertIn("stop_loss", {event["event_type"] for event in portfolio["position_events"]})

    def test_records_fresh_price_risks_and_counts_only_trading_days(self):
        self._buy(take_profit_price=11, planned_holding_days=1)
        self._next_session(12, quote_time="2026-07-17 15:00:00")
        stale = paper_trading.get_paper_portfolio()
        self.assertEqual([event["event_type"] for event in stale["active_position_risks"]], ["plan_due"])
        self.assertEqual(stale["active_position_risks"][0]["details"]["held_days"], 1)

        self._next_session(12)
        self.market_context.return_value["trade_gate"]["max_single_position_pct"] = 5
        for _ in range(2):
            portfolio = paper_trading.get_paper_portfolio()
        self.assertEqual(
            {event["event_type"] for event in portfolio["active_position_risks"]},
            {"take_profit", "plan_due", "position_limit"},
        )
        self.assertEqual(sum(event["event_type"] == "take_profit" for event in portfolio["position_events"]), 1)
        self.assertEqual(sum(event["event_type"] == "position_limit" for event in portfolio["position_events"]), 1)

    def test_background_monitor_records_risk_without_portfolio_request(self):
        self._buy(stop_loss_price=9.5)
        self._next_session(9)
        current = {
            "current_time": "2026-07-20 10:01:00", "trade_date": "2026-07-20",
            "is_open": True, "calendar_ready": True,
        }
        with (
            patch.object(paper_monitor, "get_a_share_market_status", return_value=current),
            patch.object(paper_monitor, "fetch_market_snapshot") as fetch,
            patch.object(paper_monitor, "upsert_market_snapshot"),
        ):
            paper_monitor.refresh_paper_monitor(current)
            fetch.assert_called_once()
            self.assertEqual(fetch.call_args.args[0][0]["stock_code"], "000001")
            state = paper_monitor.load_paper_monitor_status()
        self.assertEqual(state["last_checked_at"], current["current_time"])
        with db.get_connection() as connection:
            self.assertEqual(connection.execute(
                "SELECT COUNT(*) FROM paper_position_events WHERE event_type = 'stop_loss'"
            ).fetchone()[0], 1)

    def test_monitor_marks_provider_error_and_reports_last_quote(self):
        self._buy(stop_loss_price=9.5)
        self._next_session(9)
        self.trade_time.return_value = "2026-07-20 10:05:00"
        with db.get_connection() as connection:
            connection.execute("UPDATE stock_market_snapshot SET book_time = trade_time")
        current = {
            "current_time": "2026-07-20 10:05:00", "trade_date": "2026-07-20",
            "is_open": True, "calendar_ready": True,
        }
        with (
            patch.object(paper_monitor, "get_a_share_market_status", return_value=current),
            patch.object(paper_monitor, "fetch_market_snapshot", side_effect=OSError),
        ):
            paper_monitor.refresh_paper_monitor(current)
            state = paper_monitor.load_paper_monitor_status()
        self.assertEqual(state["status"], "warning")
        self.assertEqual(state["stocks"][0]["status"], "stale")
        self.assertEqual(state["stocks"][0]["quote_time"], "2026-07-20 10:00:00")
        self.assertIsNone(state["last_success_at"])
        self.assertIsNotNone(state["last_error"])

    def test_old_same_day_quote_does_not_record_stop(self):
        self._buy(stop_loss_price=9.5)
        self._next_session(9)
        self.trade_time.return_value = "2026-07-20 10:05:00"
        portfolio = paper_trading.get_paper_portfolio()
        self.assertEqual(portfolio["active_position_risks"], [])
        self.assertEqual(portfolio["risk_diagnosis"]["position_actions"], [])

    def test_risk_rejection_keeps_trade_and_timeline_unchanged(self):
        with db.get_connection() as connection:
            connection.execute("UPDATE stock_market_snapshot SET change_pct = 9.8")
        with self.assertRaisesRegex(ValueError, "禁止在接近涨停时追买"):
            self._buy()
        self.assertEqual(paper_trading.get_paper_portfolio()["position_events"], [])

    def test_legacy_trades_are_available_without_inventing_past_plan_events(self):
        self._buy()
        with db.get_connection() as connection:
            connection.execute("DELETE FROM paper_position_events")
        events = paper_trading.get_paper_portfolio()["position_events"]
        self.assertEqual([event["event_type"] for event in events], ["buy"])
