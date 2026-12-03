from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ashare_data import db, paper_orders, paper_trading


def market(time, *, open_market=True, next_open=None):
    return {"current_time": time, "trade_date": time[:10], "is_open": open_market, "next_open": next_open}


class PaperLimitOrderTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(db, "DB_PATH", Path(directory) / "market.db"))
        self.status = self.enterContext(patch.object(
            paper_orders, "get_a_share_market_status", return_value=market("2026-12-02 10:00:00"),
        ))
        self.enterContext(patch.object(paper_trading, "load_market_risk_context", return_value={"trade_gate": {
            "allow_new_positions": True, "max_single_position_pct": 12, "max_total_position_pct": 60,
        }}))
        db.init_db()
        with db.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO stock_market_snapshot (stock_code, market, stock_name, price, change_pct,
                    source, trade_time, fetched_at)
                VALUES ('000001', 'SZ', '测试股票', 10, 0, 'test', '2026-12-02 10:00:00', '2026-12-02T02:00:00Z')
                """
            )

    def submit(self, request_id="buy-1", **overrides):
        values = {"stock_code": "000001", "side": "buy", "quantity": 100, "limit_price": 10.05}
        values.update(overrides)
        return paper_orders.submit_limit_order(request_id=request_id, **values)

    def quote(self, time, *, bid=9.99, ask=10, bid_lots=10, ask_lots=10):
        with db.get_connection() as connection:
            connection.execute(
                """
                UPDATE stock_market_snapshot SET book_time = ?, best_bid = ?, best_ask = ?,
                    bid_lots = ?, ask_lots = ?, limit_up_price = 11, limit_down_price = 9, trade_time = ?
                WHERE stock_code = '000001'
                """,
                (time, bid, ask, bid_lots, ask_lots, time),
            )

    def current(self, order_id):
        return next(row for row in paper_orders.list_limit_orders() if row["id"] == order_id)

    def test_idempotent_submission_concurrent_matching_and_linked_trade(self):
        signal = datetime.fromisoformat("2026-12-02T01:59:00+00:00")
        order = self.submit(plan={"entry_reason": "测试"}, signal_time=signal)
        self.assertEqual(order["signal_time"], "2026-12-02 09:59:00")
        self.assertEqual(self.submit(plan={"entry_reason": "测试"}, signal_time=signal)["id"], order["id"])
        with self.assertRaisesRegex(ValueError, "另一笔委托"):
            self.submit(quantity=200)
        self.quote("2026-12-02 10:00:01")
        now = market("2026-12-02 10:00:02")
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(paper_orders.process_limit_orders, [now, now])), [0, 1])
        filled = self.current(order["id"])
        self.assertEqual(filled["status"], "filled")
        self.assertLessEqual(filled["fill_price"], filled["limit_price"])
        self.assertEqual(filled["quote_time"], "2026-12-02 10:00:01")
        with db.get_connection() as connection:
            trades = connection.execute("SELECT id FROM paper_trades").fetchall()
            self.assertEqual([row["id"] for row in trades], [filled["fill_trade_id"]])

    def test_blocks_stale_same_time_locked_and_out_of_price_quotes(self):
        order = self.submit()
        for quote_time, ask, reason in [
            ("2026-12-02 10:00:00", 10, "新鲜盘口"),
            ("2026-12-02 10:00:01", 10, "新鲜盘口"),
            ("2026-12-02 10:02:00", None, "对手盘"),
            ("2026-12-02 10:02:00", 10.05, "未达到限价"),
        ]:
            with self.subTest(quote_time=quote_time, ask=ask):
                self.quote(quote_time, ask=ask)
                self.assertEqual(paper_orders.process_limit_orders(market("2026-12-02 10:02:01")), 0)
                self.assertIn(reason, self.current(order["id"])["last_reason"])

    def test_displayed_quantity_is_not_reused_by_two_orders(self):
        first = self.submit()
        second = self.submit("buy-2")
        self.quote("2026-12-02 10:00:01", ask_lots=1)
        self.assertEqual(paper_orders.process_limit_orders(market("2026-12-02 10:00:02")), 1)
        self.assertEqual(self.current(first["id"])["status"], "filled")
        self.assertIn("数量不足", self.current(second["id"])["last_reason"])

    def test_after_hours_uses_next_session_and_can_expire_or_cancel(self):
        after = market("2026-12-02 16:00:00", open_market=False, next_open="2026-12-03 09:30:00")
        self.status.return_value = after
        order = self.submit()
        cancel = self.submit("buy-2")
        self.assertEqual(order["trade_date"], "2026-12-03")
        self.assertEqual(paper_orders.cancel_limit_order(cancel["id"])["status"], "cancelled")
        self.assertEqual(paper_orders.process_limit_orders(after), 0)
        self.assertEqual(self.current(order["id"])["status"], "pending")
        paper_orders.process_limit_orders(market("2026-12-03 15:00:01", open_market=False))
        self.assertEqual(self.current(order["id"])["status"], "expired")
        self.assertEqual(self.current(cancel["id"])["status"], "cancelled")

    def test_t_plus_one_waits_without_creating_sell_fill(self):
        self.submit()
        self.quote("2026-12-02 10:00:01")
        self.assertEqual(paper_orders.process_limit_orders(market("2026-12-02 10:00:02")), 1)
        self.status.return_value = market("2026-12-02 10:00:03")
        sell = self.submit("sell-1", side="sell", limit_price=9.90)
        self.quote("2026-12-02 10:00:04")
        self.assertEqual(paper_orders.process_limit_orders(market("2026-12-02 10:00:05")), 0)
        self.assertIn("T+1限制", self.current(sell["id"])["last_reason"])
        with db.get_connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM paper_trades").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT quantity FROM paper_positions").fetchone()[0], 100)
