from __future__ import annotations

import json
from datetime import datetime
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .ai_trade import (
    apply_ai_trade_decision,
    generate_ai_trade_decision,
    generate_trade_recommendations,
    list_ai_trade_decisions,
)
from .api_queries import load_ai_screening, load_fund_ranking, load_market_overview, load_market_page, load_stock_detail
from .backtesting import run_backtest
from .db import init_db
from .eastmoney_kline import fetch_stock_kline
from .market_clock import get_a_share_market_status
from .data_health import load_data_health
from .market_refresh_service import (
    refresh_market_data,
    start_market_refresh_scheduler,
    stop_market_refresh_scheduler,
)
from .paper_history import backfill_paper_history, load_paper_history_coverage
from .paper_monitor import load_paper_monitor_status
from .paper_orders import cancel_limit_order, list_limit_orders, submit_limit_order
from .paper_performance import load_paper_performance, refresh_performance_benchmark
from .paper_trading import execute_paper_order, get_paper_portfolio, update_trade_review, upsert_trade_plan
from .recommendation_performance import load_recommendation_performance
from .screening_chat_history import load_screening_chat_history, save_screening_chat_history
from .selection_research import load_selection_review, refresh_selection_sources, selection_refresh_codes
from .screening_ai import analyze_screening_chat, stream_screening_chat
from .stock_market import sync_stock_market_snapshot
from .stock_changes import load_stock_change_history, load_stock_change_types, sync_stock_changes
from .strategy_lab import load_latest_strategy_stability, run_strategy_lab, run_strategy_stability_lab
from .strategy_prevalidation import get_candidate_prevalidation_status
from .watchlist import delete_watchlist_item, update_watchlist_targets


class RefreshRequest(BaseModel):
    stock_codes: list[str] | None = None
    trade_date: str | None = None


class WatchlistUpdateRequest(BaseModel):
    display_name: str | None = None
    notes: str | None = None
    buy_price: float | None = Field(default=None, ge=0)
    take_profit_price: float | None = Field(default=None, ge=0)
    stop_loss_price: float | None = Field(default=None, ge=0)
    default_trade_quantity: int | None = Field(default=None, ge=100)


class PaperOrderRequest(BaseModel):
    stock_code: str
    side: Literal["buy", "sell"]
    quantity: int = Field(ge=100)
    price: float | None = Field(default=None, gt=0)
    note: str = ""
    plan: dict[str, object] | None = None
    review: dict[str, object] | None = None


class PaperReviewRequest(BaseModel):
    exit_reason: str | None = None
    review_rating: Literal["good", "ok", "bad"] | None = None
    review_summary: str | None = None
    lessons_learned: str | None = None


class PaperPlanRequest(BaseModel):
    entry_reason: str | None = None
    planned_holding_days: int | None = Field(default=None, ge=1)
    stop_loss_price: float | None = Field(default=None, ge=0)
    take_profit_price: float | None = Field(default=None, ge=0)
    invalidation_condition: str | None = None
    plan_note: str | None = None


class PaperLimitOrderRequest(BaseModel):
    request_id: str = Field(min_length=1, max_length=128)
    stock_code: str
    side: Literal["buy", "sell"]
    quantity: int = Field(ge=100)
    limit_price: float = Field(gt=0, allow_inf_nan=False)
    signal_time: datetime | None = None
    note: str = ""
    plan: PaperPlanRequest | None = None


class ScreeningChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1)


class ScreeningChatSettings(BaseModel):
    provider: str
    model: str
    apiKey: str = ""
    baseUrl: str = ""
    systemPrompt: str = ""
    temperature: float = Field(default=0.3, ge=0, le=2)
    maxTokens: int = Field(default=4000, ge=256, le=16000)


class ScreeningChatRequest(BaseModel):
    summary: dict[str, object] | None = None
    items: list[dict[str, object]] = Field(default_factory=list)
    messages: list[ScreeningChatMessage] = Field(default_factory=list)
    settings: ScreeningChatSettings


class PersistedChatMessage(BaseModel):
    id: str | None = None
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1)
    stockCodes: list[str] = Field(default_factory=list)


class ScreeningChatHistoryRequest(BaseModel):
    contextKey: str = Field(min_length=1)
    summary: dict[str, object] | None = None
    messages: list[PersistedChatMessage] = Field(default_factory=list)


class AiTradeDecisionRequest(BaseModel):
    settings: ScreeningChatSettings


app = FastAPI(title="A-Share Data API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup() -> None:
    init_db()
    get_a_share_market_status(refresh_if_missing=True)
    start_market_refresh_scheduler()


@app.on_event("shutdown")
def on_shutdown() -> None:
    stop_market_refresh_scheduler()


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/summary")
def summary() -> dict[str, object]:
    return load_market_overview()


@app.get("/api/data-health")
def data_health() -> dict[str, object]:
    return load_data_health()


@app.get("/api/fund-ranking")
def fund_ranking(
    period: Literal["1d", "3d", "13d"] = "1d",
    limit: int = 200,
) -> dict[str, object]:
    return load_fund_ranking(period=period, limit=limit)


@app.get("/api/stocks")
def stocks(
    page: int = 1,
    page_size: int = 100,
    search: str = "",
    sort_by: str = "change_pct",
    sort_order: Literal["asc", "desc"] = "desc",
    watchlist_only: bool = False,
) -> dict[str, object]:
    return load_market_page(
        page=page,
        page_size=page_size,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        watchlist_only=watchlist_only,
    )


@app.get("/api/watchlist")
def watchlist(
    page: int = 1,
    page_size: int = 100,
    search: str = "",
    sort_by: str = "change_pct",
    sort_order: Literal["asc", "desc"] = "desc",
) -> dict[str, object]:
    return load_market_page(
        page=page,
        page_size=page_size,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        watchlist_only=True,
    )


@app.get("/api/screening")
def screening(
    preset: Literal["momentum", "rebound"] = "momentum",
    limit: int = 60,
    query: str = "",
    scope: Literal["all", "watchlist"] = "all",
    min_change_pct: float | None = None,
    min_turnover_ratio: float | None = None,
    min_volume_ratio: float | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    max_pe_ratio: float | None = None,
    min_total_market_value: float | None = None,
    max_total_market_value: float | None = None,
) -> dict[str, object]:
    return load_ai_screening(
        preset=preset,
        limit=limit,
        query=query,
        scope=scope,
        min_change_pct=min_change_pct,
        min_turnover_ratio=min_turnover_ratio,
        min_volume_ratio=min_volume_ratio,
        min_price=min_price,
        max_price=max_price,
        max_pe_ratio=max_pe_ratio,
        min_total_market_value=min_total_market_value,
        max_total_market_value=max_total_market_value,
    )


@app.post("/api/screening/chat")
def screening_chat(payload: ScreeningChatRequest) -> dict[str, object]:
    try:
        return analyze_screening_chat(
            settings=payload.settings.model_dump(),
            messages=[message.model_dump() for message in payload.messages],
            summary=payload.summary,
            items=payload.items,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except RuntimeError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@app.post("/api/screening/chat/stream")
def screening_chat_stream(payload: ScreeningChatRequest) -> StreamingResponse:
    try:
        stream = stream_screening_chat(
            settings=payload.settings.model_dump(),
            messages=[message.model_dump() for message in payload.messages],
            summary=payload.summary,
            items=payload.items,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    def event_stream():
        try:
            for event in stream:
                yield _format_sse(event["event"], event["data"])
        except RuntimeError as error:
            yield _format_sse("error", {"message": str(error)})
        except Exception as error:  # pragma: no cover - defensive guard for stream transport
            yield _format_sse("error", {"message": f"流式分析失败：{error}"})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/screening/chat/history")
def screening_chat_history(context_key: str) -> dict[str, object]:
    return load_screening_chat_history(context_key)


@app.put("/api/screening/chat/history")
def save_screening_history(payload: ScreeningChatHistoryRequest) -> dict[str, object]:
    try:
        return save_screening_chat_history(
            context_key=payload.contextKey,
            summary=payload.summary,
            messages=[message.model_dump() for message in payload.messages],
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.post("/api/stocks/refresh")
def refresh_stocks(payload: RefreshRequest) -> dict[str, object]:
    if not payload.stock_codes and payload.trade_date is None:
        return refresh_market_data()
    return sync_stock_market_snapshot(
        trade_date=payload.trade_date,
        stock_codes=payload.stock_codes,
    )


@app.get("/api/stock-changes/types")
def stock_change_types() -> dict[str, object]:
    return load_stock_change_types()


@app.get("/api/stock-changes")
def stock_changes(
    change_types: str = "",
    page: int = 1,
    page_size: int = 80,
    persist: bool = True,
) -> dict[str, object]:
    try:
        return sync_stock_changes(
            change_types=change_types,
            page=page,
            page_size=page_size,
            persist=persist,
        )
    except Exception as error:  # pragma: no cover - upstream response instability
        raise HTTPException(status_code=502, detail=f"获取盘中异动失败：{error}") from error


@app.get("/api/stock-changes/history")
def stock_change_history(
    page: int = 1,
    page_size: int = 80,
    keyword: str = "",
    start_date: str | None = None,
    end_date: str | None = None,
    direction: Literal["all", "bullish", "bearish", "neutral"] = "all",
    change_types: str = "",
) -> dict[str, object]:
    return load_stock_change_history(
        page=page,
        page_size=page_size,
        keyword=keyword,
        start_date=start_date,
        end_date=end_date,
        direction=direction,
        change_types=change_types,
    )


@app.get("/api/stocks/{stock_code}")
def stock_detail(stock_code: str) -> dict[str, object]:
    result = load_stock_detail(stock_code)
    if not result["snapshot"]:
        raise HTTPException(status_code=404, detail="stock not found")
    return result


@app.get("/api/stocks/{stock_code}/kline")
def stock_kline(
    stock_code: str,
    interval: Literal["1m", "5m", "15m", "30m", "60m", "day", "week", "month"] = "day",
    adjust: Literal["none", "raw", "qfq", "hfq"] = "qfq",
    limit: int = 240,
) -> dict[str, object]:
    try:
        return fetch_stock_kline(
            stock_code,
            interval=interval,
            adjust=adjust,
            limit=limit,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:  # pragma: no cover - upstream response instability
        raise HTTPException(status_code=502, detail=f"kline fetch failed: {error}") from error


@app.get("/api/paper/portfolio")
def paper_portfolio() -> dict[str, object]:
    return get_paper_portfolio()


@app.get("/api/market/status")
def market_status() -> dict[str, object]:
    return get_a_share_market_status(refresh_if_missing=True)


@app.get("/api/ai-trade/decisions")
def ai_trade_decisions(
    stock_code: str | None = None,
    limit: int = 20,
) -> dict[str, object]:
    return {
        "items": list_ai_trade_decisions(
            stock_code=stock_code,
            limit=limit,
        )
    }


@app.get("/api/ai-trade/recommendations")
def ai_trade_recommendations(limit: int = 6) -> dict[str, object]:
    return generate_trade_recommendations(limit=limit)


@app.get("/api/strategy-prevalidation/status")
def strategy_prevalidation_status() -> dict[str, object]:
    return get_candidate_prevalidation_status()


@app.get("/api/ai-trade/research")
def ai_trade_research(run_id: int | None = None) -> dict[str, object]:
    return load_selection_review("default", run_id=run_id)


@app.post("/api/ai-trade/research/refresh")
def refresh_ai_trade_research() -> dict[str, object]:
    try:
        return refresh_selection_sources(selection_refresh_codes("default"))
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.get("/api/ai-trade/performance")
def ai_trade_performance(limit: int = 60) -> dict[str, object]:
    return load_recommendation_performance(limit=limit)


@app.post("/api/ai-trade/decisions/{stock_code}")
def create_ai_trade_decision(stock_code: str, payload: AiTradeDecisionRequest) -> dict[str, object]:
    try:
        decision = generate_ai_trade_decision(
            stock_code=stock_code,
            settings=payload.settings.model_dump(),
        )
        return {"decision": decision}
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except RuntimeError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@app.post("/api/ai-trade/decisions/{decision_id}/apply")
def apply_generated_ai_trade_decision(decision_id: int) -> dict[str, object]:
    try:
        return apply_ai_trade_decision(decision_id, execute_order=False)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.post("/api/ai-trade/decisions/{decision_id}/execute")
def execute_generated_ai_trade_decision(decision_id: int) -> dict[str, object]:
    try:
        return apply_ai_trade_decision(decision_id, execute_order=True)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.get("/api/paper/performance")
def paper_performance() -> dict[str, object]:
    return load_paper_performance()


@app.post("/api/paper/performance/benchmark/refresh")
def paper_performance_benchmark() -> dict[str, object]:
    try:
        return refresh_performance_benchmark()
    except Exception as error:
        raise HTTPException(status_code=502, detail="沪深300指数历史行情同步失败") from error


@app.get("/api/paper/monitor")
def paper_monitor() -> dict[str, object]:
    return load_paper_monitor_status()


@app.get("/api/paper/history")
def paper_history() -> dict[str, object]:
    return load_paper_history_coverage()


@app.post("/api/paper/history/{stock_code}/backfill")
def paper_history_backfill(stock_code: str) -> dict[str, object]:
    try:
        return backfill_paper_history(stock_code)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.get("/api/paper/limit-orders")
def paper_limit_orders() -> dict[str, object]:
    return {"items": list_limit_orders()}


@app.post("/api/paper/limit-orders", status_code=201)
def create_limit_order(payload: PaperLimitOrderRequest) -> dict[str, object]:
    try:
        return submit_limit_order(**payload.model_dump(exclude_none=True))
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.delete("/api/paper/limit-orders/{order_id}")
def delete_limit_order(order_id: int) -> dict[str, object]:
    try:
        return cancel_limit_order(order_id)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.post("/api/paper/orders")
def create_paper_order(payload: PaperOrderRequest) -> dict[str, object]:
    try:
        return execute_paper_order(
            stock_code=payload.stock_code,
            side=payload.side,
            quantity=payload.quantity,
            price=payload.price,
            note=payload.note,
            plan=payload.plan,
            review=payload.review,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.put("/api/paper/plans/{plan_id}/review")
def save_paper_review(plan_id: int, payload: PaperReviewRequest) -> dict[str, object]:
    try:
        plan = update_trade_review(
            plan_id,
            exit_reason=payload.exit_reason,
            review_rating=payload.review_rating,
            review_summary=payload.review_summary,
            lessons_learned=payload.lessons_learned,
        )
        return {"status": "ok", "plan": plan}
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


def _format_sse(event: str, data: dict[str, object]) -> str:
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


@app.put("/api/paper/plans/{stock_code}")
def save_trade_plan(stock_code: str, payload: PaperPlanRequest) -> dict[str, object]:
    try:
        plan = upsert_trade_plan(
            stock_code=stock_code,
            entry_reason=payload.entry_reason,
            planned_holding_days=payload.planned_holding_days,
            stop_loss_price=payload.stop_loss_price,
            take_profit_price=payload.take_profit_price,
            invalidation_condition=payload.invalidation_condition,
            plan_note=payload.plan_note,
        )
        return {"status": "ok", "plan": plan}
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.get("/api/backtest/{stock_code}")
def backtest(
    stock_code: str,
    fast_period: int = 5,
    slow_period: int = 20,
    initial_cash: float = 100000.0,
) -> dict[str, object]:
    try:
        return run_backtest(
            stock_code,
            fast_period=fast_period,
            slow_period=slow_period,
            initial_cash=initial_cash,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.get("/api/strategy-lab/{stock_code}")
def strategy_lab(
    stock_code: str,
    initial_cash: float = 100000.0,
    max_position_pct: float = 30.0,
) -> dict[str, object]:
    try:
        return run_strategy_lab(
            stock_code,
            initial_cash=initial_cash,
            max_position_pct=max_position_pct / 100,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.get("/api/strategy-stability")
def strategy_stability(
    stock_codes: str | None = None,
    max_stocks: int = 8,
    initial_cash: float = 100000.0,
    max_position_pct: float = 30.0,
) -> dict[str, object]:
    try:
        requested_codes = [item.strip() for item in stock_codes.split(",") if item.strip()] if stock_codes else None
        return run_strategy_stability_lab(
            requested_codes,
            max_stocks=max_stocks,
            initial_cash=initial_cash,
            max_position_pct=max_position_pct / 100,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.get("/api/strategy-stability/latest")
def latest_strategy_stability() -> dict[str, object]:
    return load_latest_strategy_stability()


@app.put("/api/watchlist/{stock_code}")
def upsert_watchlist(stock_code: str, payload: WatchlistUpdateRequest) -> dict[str, object]:
    try:
        normalized_code = update_watchlist_targets(
            stock_code,
            display_name=payload.display_name,
            notes=payload.notes,
            buy_price=payload.buy_price,
            take_profit_price=payload.take_profit_price,
            stop_loss_price=payload.stop_loss_price,
            default_trade_quantity=payload.default_trade_quantity,
        )
        return {"stock_code": normalized_code, "status": "ok"}
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.delete("/api/watchlist/{stock_code}")
def delete_watchlist(stock_code: str) -> dict[str, object]:
    delete_watchlist_item(stock_code)
    return {"stock_code": stock_code, "status": "ok"}
