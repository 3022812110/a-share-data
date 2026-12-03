import json
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ashare_data import db, selection_research
from ashare_data.ai_trade import _insert_recommendation_run, _select_candidates
from ashare_data.market_clock import CHINA_TZ


class SelectionResearchTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(db, "DB_PATH", Path(directory) / "market.db"))
        db.init_db()

    def test_computes_comparable_industry_returns_and_ignores_future_notices(self):
        now = datetime(2026, 12, 2, 10, 5, tzinfo=CHINA_TZ)
        quote_time = "2026-12-02 10:00:00"
        with db.get_connection() as conn:
            conn.executemany(
                "INSERT INTO stock_industry_memberships VALUES (?, '电子', '同一口径', '2026-11-30', '2026-12-02T01:00:00Z')",
                [("000001",), ("000002",), ("000003",), ("000004",)],
            )
            conn.executemany(
                """
                INSERT INTO stock_market_snapshot (stock_code, stock_name, market, change_pct, volume, source, trade_time, fetched_at)
                VALUES (?, '测试', 'SZ', ?, 1000, 'test', ?, '2026-12-02T02:00:00Z')
                """,
                [("000001", 4, quote_time), ("000002", 2, quote_time), ("000003", 0, quote_time),
                 ("000004", 50, "2026-12-02 15:00:00")],
            )
            conn.execute(
                """
                INSERT INTO market_index_snapshot (index_code, index_name, change_pct, source, trade_time, fetched_at)
                VALUES ('sh000300', '沪深300', 1, 'test', ?, '2026-12-02T02:00:00Z')
                """,
                (quote_time,),
            )
            notices = [
                {"title": "关于收到立案告知书", "display_time": "2026-12-02 14:00:00:250"},
                {"title": "撤销退市风险警示", "display_time": "2026-12-02 09:00:00:250"},
                {"title": "股东拟减持股份", "display_time": "2026-12-02 09:00:00:250"},
            ]
            conn.execute("INSERT INTO paper_selection_notice_cache VALUES ('000001', ?, '2026-12-02T02:00:00Z')",
                         (json.dumps(notices),))

        evidence, summary = selection_research.load_selection_research(
            [{"stock_code": "000001", "change_pct": 4, "trade_time": quote_time}],
            {"account": {"total_assets": 20000}, "positions": [{"stock_code": "000002", "market_value": 2000}]},
            "2026-12-02", now=now,
        )
        row = evidence["000001"]
        self.assertEqual(row["industry_change_pct"], 2)
        self.assertEqual(row["industry_sample_count"], 3)
        self.assertEqual(row["relative_industry_pp"], 2)
        self.assertEqual(row["relative_market_pp"], 3)
        self.assertEqual(row["notice_matches"][0]["title"], "股东拟减持股份")
        self.assertFalse(row["notice_hold"])
        self.assertEqual(summary["industry_positions"][0]["weight_pct"], 10)

    def test_catch_all_classification_does_not_create_industry_exposure(self):
        now = datetime(2026, 12, 2, 10, tzinfo=CHINA_TZ)
        with db.get_connection() as conn:
            conn.execute("INSERT INTO stock_industry_memberships VALUES ('000001', '其它行业', '新浪行业', '2026-12-02', '2026-12-02T01:00:00Z')")
        evidence, summary = selection_research.load_selection_research(
            [{"stock_code": "000001"}],
            {"account": {"total_assets": 20000}, "positions": [{"stock_code": "000001", "market_value": 2000}]},
            "2026-12-02", now=now,
        )
        self.assertIsNone(evidence["000001"]["industry"])
        self.assertEqual(summary["unclassified_position_pct"], 10)

    def test_notice_and_concentration_demote_buy_while_baseline_is_kept(self):
        stock = {
            "stock_code": "000001", "stock_name": "样例", "price": 20, "score": 60,
            "strategy_evidence": {"action": "support", "reason": "策略通过", "position_multiplier": 1},
            "selection_evidence": {"classification": "同一口径", "industry": "电子", "score_delta": 2,
                                   "notice_hold": True, "industry_position_value": 0},
        }
        inputs = dict(limit=3, total_assets=20000, cash_balance=15000, current_market_value=0,
                      market_context={"trade_gate": {"max_total_position_pct": 35, "max_single_position_pct": 10}},
                      topic_context={})
        original, _, _, _ = _select_candidates([stock], **inputs, research_enabled=False)
        research, audit, _, _ = _select_candidates([stock], **inputs, research_enabled=True)
        self.assertEqual(original[0]["action"], "buy")
        self.assertEqual(research[0]["action"], "watch")
        self.assertIn("公告", audit["000001"]["reason"])

        stock["selection_evidence"].update(notice_hold=False, industry_position_value=2300)
        research, audit, _, _ = _select_candidates([stock], **inputs, research_enabled=True)
        self.assertEqual(research[0]["action"], "watch")
        self.assertIn("行业额度", audit["000001"]["reason"])

    def test_persists_audit_and_deduplicates_each_policy_by_stock_and_day(self):
        for offset in range(2):
            _insert_recommendation_run(
                account_id="default", account_snapshot={}, market_context={}, topic_context={},
                strategy_context={"selection_research": {"version": "research-v1"}},
                recommendations=[], generated_at=f"2026-11-25T03:0{offset}:00Z", trade_date="2026-11-25",
                audit=[{"stock_code": "000001", "decision": {"action": "watch"}, "baseline": {"action": "buy"}}],
            )
        with db.get_connection() as conn:
            conn.executemany("INSERT INTO trade_calendar VALUES (?, ?, 0, '2026-12-02T02:00:00Z')",
                             [("2026-11-26", 1), ("2026-11-27", 1), ("2026-11-28", 0), ("2026-11-29", 0),
                              ("2026-11-30", 1), ("2026-12-01", 1), ("2026-12-02", 1)])
            conn.executemany(
                """
                INSERT INTO daily_bars (stock_code, trade_time, trade_date, open, close, source, adjust_type, k_type, fetched_at)
                VALUES ('000001', ?, ?, 10, ?, 'tencent', 1, 1, '2026-12-02T08:00:00Z')
                """,
                [(day, day, close) for day, close in [("2026-11-26", 10), ("2026-11-27", 10), ("2026-11-30", 10),
                                                     ("2026-12-01", 10), ("2026-12-02", 11)]],
            )
        with patch.object(selection_research, "completed_calendar_cutoff", return_value=date(2026, 12, 2)):
            data = selection_research.load_selection_review("default")
            old = selection_research.load_selection_review("default", run_id=data["runs"][-1]["id"])
        self.assertEqual(data["comparison"]["baseline"], {"signals": 1, "observed": 1, "avg_return_pct": 10.0})
        self.assertEqual(data["comparison"]["research"]["signals"], 0)
        self.assertEqual(len(data["candidates"]), 1)
        self.assertNotEqual(data["run_id"], old["run_id"])
