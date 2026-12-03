import React from "react";
import { App as AntApp, Button, Drawer, Form, Input, InputNumber, Layout, Menu, Modal, Select, Space, Switch, Typography } from "antd";
import {
  BarChartOutlined,
  BankOutlined,
  FundProjectionScreenOutlined,
  LineChartOutlined,
  ReloadOutlined,
  RiseOutlined,
  StarOutlined,
  ThunderboltOutlined,
} from "@ant-design/icons";

import { request } from "./lib/api";
import { loadModelSettings, persistModelSettings } from "./lib/aiModelSettings";
import MarketOverviewPanel from "./components/MarketOverviewPanel";
import AiModelSettingsModal from "./components/AiModelSettingsModal";
import PaperPortfolioPanel from "./components/PaperPortfolioPanel";
import StockDetailPage from "./components/StockDetailPage";
import StockTable from "./components/StockTable";
import ScreeningChatPanel from "./components/ScreeningChatPanel";
import AnalysisSidebar from "./components/AnalysisSidebar";
import StockChangesPanel from "./components/StockChangesPanel";
import DataHealthBar from "./components/DataHealthBar";
import FundRankingPanel from "./components/FundRankingPanel";

const { Header, Sider, Content } = Layout;
const { Title, Text } = Typography;

// 第三方模型的选股分析暂时关闭；AI 模拟交易功能继续保留。
const ENABLE_AI_ANALYSIS = false;

const sortOptions = [
  { value: "change_pct", label: "涨跌幅" },
  { value: "turnover_ratio", label: "换手率" },
  { value: "volume_ratio", label: "量比" },
  { value: "total_market_value", label: "总市值" },
  { value: "buy_distance_pct", label: "距离买入价" },
];

const menuItems = [
  { key: "all", icon: <FundProjectionScreenOutlined />, label: "所有股票" },
  { key: "funds", icon: <RiseOutlined />, label: "资金榜" },
  { key: "watch", icon: <StarOutlined />, label: "我的自选" },
  { key: "changes", icon: <ThunderboltOutlined />, label: "盘中异动" },
  ...(ENABLE_AI_ANALYSIS
    ? [{ key: "analysis", icon: <BarChartOutlined />, label: "AI分析" }]
    : []),
  { key: "paper", icon: <BankOutlined />, label: "AI交易" },
];

const screeningDefaults = {
  query: "",
  scope: "all",
  min_change_pct: undefined,
  min_turnover_ratio: undefined,
  min_volume_ratio: undefined,
  min_price: undefined,
  max_price: undefined,
  max_pe_ratio: undefined,
  limit: 80,
};

export default function StockWorkspace() {
  const { message } = AntApp.useApp();
  const [activeMenu, setActiveMenu] = React.useState("all");
  const [summary, setSummary] = React.useState({});
  const [items, setItems] = React.useState([]);
  const [total, setTotal] = React.useState(0);
  const [page, setPage] = React.useState(1);
  const [pageSize, setPageSize] = React.useState(50);
  const [search, setSearch] = React.useState("");
  const [sortBy, setSortBy] = React.useState("change_pct");
  const [sortOrder, setSortOrder] = React.useState("desc");
  const [watchlistOnly, setWatchlistOnly] = React.useState(false);
  const [selectedCode, setSelectedCode] = React.useState("");
  const [detailPageOpen, setDetailPageOpen] = React.useState(false);
  const [detail, setDetail] = React.useState(null);
  const [loading, setLoading] = React.useState(false);
  const [detailLoading, setDetailLoading] = React.useState(false);
  const [refreshing, setRefreshing] = React.useState(false);
  const [saving, setSaving] = React.useState(false);
  const [screeningPreset, setScreeningPreset] = React.useState("momentum");
  const [screeningFilters, setScreeningFilters] = React.useState(() => ({ ...screeningDefaults }));
  const [screeningData, setScreeningData] = React.useState([]);
  const [screeningSummary, setScreeningSummary] = React.useState(null);
  const [screeningLoading, setScreeningLoading] = React.useState(false);
  const [analysisPanelOpen, setAnalysisPanelOpen] = React.useState(false);
  const [backtest, setBacktest] = React.useState(null);
  const [backtesting, setBacktesting] = React.useState(false);
  const limitOrderRequest = React.useRef(null);
  const [paperPortfolio, setPaperPortfolio] = React.useState({ account: {}, positions: [], trades: [] });
  const [paperLoading, setPaperLoading] = React.useState(false);
  const [paperOrdering, setPaperOrdering] = React.useState(false);
  const [planSaving, setPlanSaving] = React.useState(false);
  const [reviewTarget, setReviewTarget] = React.useState(null);
  const [reviewSaving, setReviewSaving] = React.useState(false);
  const [tradeQuantities, setTradeQuantities] = React.useState({});
  const [modelSettings, setModelSettings] = React.useState(loadModelSettings);
  const [draftModelSettings, setDraftModelSettings] = React.useState(loadModelSettings);
  const [modelSettingsOpen, setModelSettingsOpen] = React.useState(false);
  const [aiTradeDecisions, setAiTradeDecisions] = React.useState([]);
  const [aiTradeLoading, setAiTradeLoading] = React.useState(false);
  const [aiTradeGenerating, setAiTradeGenerating] = React.useState(false);
  const [aiTradeActing, setAiTradeActing] = React.useState("");
  const [tradeRecommendations, setTradeRecommendations] = React.useState([]);
  const [tradeRecommendationSummary, setTradeRecommendationSummary] = React.useState(null);
  const [tradeRecommendationLoading, setTradeRecommendationLoading] = React.useState(false);
  const [recommendationPerformance, setRecommendationPerformance] = React.useState(null);
  const [performanceLoading, setPerformanceLoading] = React.useState(false);
  const [strategyStability, setStrategyStability] = React.useState(null);
  const [strategyStabilityLoading, setStrategyStabilityLoading] = React.useState(false);
  const [strategyPrevalidation, setStrategyPrevalidation] = React.useState(null);
  const refreshedPrevalidationJobRef = React.useRef("");
  const [form] = Form.useForm();
  const [paperForm] = Form.useForm();
  const [reviewForm] = Form.useForm();
  const paperMarketStatus = paperPortfolio?.market_status ?? {};

  const endpoint = activeMenu === "watch" ? "/api/watchlist" : "/api/stocks";

  const loadSummary = React.useCallback(async () => {
    const data = await request("/api/summary");
    setSummary(data);
  }, []);

  const loadList = React.useCallback(async () => {
    if (activeMenu === "analysis" || activeMenu === "paper" || activeMenu === "changes" || activeMenu === "funds") return;
    setLoading(true);
    try {
      const params = new URLSearchParams({
        page: String(page),
        page_size: String(pageSize),
        search,
        sort_by: sortBy,
        sort_order: sortOrder,
      });
      if (activeMenu === "all") {
        params.set("watchlist_only", String(watchlistOnly));
      }
      const data = await request(`${endpoint}?${params.toString()}`);
      setItems(data.items ?? []);
      setTotal(data.total ?? 0);
      setTradeQuantities((current) => {
        const next = { ...current };
        for (const item of data.items ?? []) {
          if (next[item.stock_code] === undefined) {
            next[item.stock_code] = item.default_trade_quantity ?? 100;
          }
        }
        return next;
      });
    } catch (error) {
      message.error(error.message || "加载列表失败");
    } finally {
      setLoading(false);
    }
  }, [activeMenu, endpoint, message, page, pageSize, search, sortBy, sortOrder, watchlistOnly]);

  const loadPaperPortfolio = React.useCallback(async () => {
    setPaperLoading(true);
    try {
      const data = await request("/api/paper/portfolio");
      setPaperPortfolio(data);
    } catch (error) {
      message.error(error.message || "加载模拟账户失败");
    } finally {
      setPaperLoading(false);
    }
  }, [activeMenu, message]);

  const refreshMarketStatus = React.useCallback(async () => {
    try {
      const data = await request("/api/market/status");
      setPaperPortfolio((current) => ({
        ...current,
        market_status: data,
      }));
    } catch {
      // 后端下单仍会强制校验；状态轮询失败时保持前端禁用或上一次状态。
    }
  }, []);

  const loadAiTradeDecisions = React.useCallback(
    async (stockCode = selectedCode) => {
      if (!stockCode) {
        setAiTradeDecisions([]);
        return;
      }
      setAiTradeLoading(true);
      try {
        const data = await request(`/api/ai-trade/decisions?stock_code=${stockCode}&limit=6`);
        setAiTradeDecisions(data.items ?? []);
      } catch (error) {
        message.error(error.message || "加载 AI 票据失败");
      } finally {
        setAiTradeLoading(false);
      }
    },
    [message, selectedCode]
  );

  const loadTradeRecommendations = React.useCallback(async () => {
    setTradeRecommendationLoading(true);
    try {
      const data = await request("/api/ai-trade/recommendations?limit=6");
      setTradeRecommendations(data.recommendations ?? []);
      setTradeRecommendationSummary(data);
      setStrategyPrevalidation(data.prevalidation ?? data.strategy_context?.prevalidation ?? null);
      setTradeQuantities((current) => {
        const next = { ...current };
        for (const item of data.recommendations ?? []) {
          if (item.action === "buy" && next[item.stock_code] === undefined) {
            next[item.stock_code] = item.recommended_quantity ?? 100;
          }
        }
        return next;
      });
    } catch (error) {
      message.error(error.message || "加载训练推荐失败");
    } finally {
      setTradeRecommendationLoading(false);
    }
  }, [message]);

  const loadRecommendationPerformance = React.useCallback(async () => {
    setPerformanceLoading(true);
    try {
      const data = await request("/api/ai-trade/performance?limit=60");
      setRecommendationPerformance(data);
    } catch (error) {
      message.error(error.message || "核算历史建议失败");
    } finally {
      setPerformanceLoading(false);
    }
  }, [message]);

  const runStrategyStability = React.useCallback(async () => {
    setStrategyStabilityLoading(true);
    try {
      const data = await request("/api/strategy-stability?max_stocks=8");
      setStrategyStability(data);
      message.success("多股票滚动样本外验证完成");
    } catch (error) {
      message.error(error.message || "策略稳定性验证失败");
    } finally {
      setStrategyStabilityLoading(false);
    }
  }, [message]);

  const loadLatestStrategyStability = React.useCallback(async () => {
    try {
      const data = await request("/api/strategy-stability/latest");
      setStrategyStability(data.status === "not_run" ? null : data);
    } catch (error) {
      message.error(error.message || "加载策略稳定性记录失败");
    }
  }, [message]);

  const loadDetail = React.useCallback(async () => {
    if (!detailPageOpen || !selectedCode) {
      setDetail(null);
      return;
    }
    setDetailLoading(true);
    try {
      const data = await request(`/api/stocks/${selectedCode}`);
      setDetail(data);
    } catch (error) {
      message.error(error.message || "加载股票详情失败");
    } finally {
      setDetailLoading(false);
    }
  }, [detailPageOpen, message, selectedCode]);

  React.useEffect(() => {
    const snapshot = detail?.snapshot;
    if (!snapshot) return;
    form.setFieldsValue({
      display_name: snapshot.display_name ?? "",
      notes: snapshot.notes ?? "",
      buy_price: snapshot.buy_price ?? undefined,
      take_profit_price: snapshot.take_profit_price ?? undefined,
      stop_loss_price: snapshot.stop_loss_price ?? undefined,
      default_trade_quantity: snapshot.default_trade_quantity ?? 100,
    });
    paperForm.setFieldsValue({
      limit_price: snapshot.price == null ? undefined : Number(Number(snapshot.price).toFixed(2)),
      quantity: snapshot.default_trade_quantity ?? 100,
      note: "",
      entry_reason: snapshot.paper_entry_reason ?? snapshot.notes ?? "",
      planned_holding_days: snapshot.paper_planned_holding_days ?? undefined,
      plan_stop_loss_price: snapshot.paper_stop_loss_price ?? snapshot.stop_loss_price ?? undefined,
      plan_take_profit_price: snapshot.paper_take_profit_price ?? snapshot.take_profit_price ?? undefined,
      invalidation_condition: snapshot.paper_invalidation_condition ?? "",
      plan_note: snapshot.paper_plan_note ?? "",
    });
  }, [detail, form, paperForm]);

  const loadScreening = React.useCallback(async () => {
    if (activeMenu !== "analysis") return;
    setScreeningLoading(true);
    try {
      const params = new URLSearchParams({
        preset: screeningPreset,
        scope: screeningFilters.scope,
        limit: String(screeningFilters.limit ?? 80),
      });
      if (screeningFilters.query?.trim()) params.set("query", screeningFilters.query.trim());
      [
        "min_change_pct",
        "min_turnover_ratio",
        "min_volume_ratio",
        "min_price",
        "max_price",
        "max_pe_ratio",
      ].forEach((key) => {
        const value = screeningFilters[key];
        if (value !== undefined && value !== null && value !== "") {
          params.set(key, String(value));
        }
      });
      const data = await request(`/api/screening?${params.toString()}`);
      setScreeningData(data.items ?? []);
      setTradeQuantities((current) => {
        const next = { ...current };
        for (const item of data.items ?? []) {
          if (next[item.stock_code] === undefined) {
            next[item.stock_code] = item.default_trade_quantity ?? 100;
          }
        }
        return next;
      });
      setScreeningSummary(data.summary ?? null);
    } catch (error) {
      message.error(error.message || "加载 AI 分析候选池失败");
    } finally {
      setScreeningLoading(false);
    }
  }, [activeMenu, message, screeningFilters, screeningPreset]);

  React.useEffect(() => {
    loadSummary().catch(() => {});
    loadPaperPortfolio().catch(() => {});
  }, [loadPaperPortfolio, loadSummary]);

  React.useEffect(() => {
    refreshMarketStatus().catch(() => {});
    const timer = window.setInterval(() => {
      refreshMarketStatus().catch(() => {});
    }, 30_000);
    return () => window.clearInterval(timer);
  }, [refreshMarketStatus]);

  React.useEffect(() => {
    if (!modelSettingsOpen) return;
    setDraftModelSettings(modelSettings);
  }, [modelSettings, modelSettingsOpen]);

  React.useEffect(() => {
    setPage(1);
    setSearch("");
    setSelectedCode("");
    setDetailPageOpen(false);
    setDetail(null);
    if (activeMenu !== "analysis") {
      setAnalysisPanelOpen(false);
    }
  }, [activeMenu]);

  React.useEffect(() => {
    if (activeMenu === "analysis") {
      loadScreening().catch(() => {});
    } else if (activeMenu === "changes") {
      return;
    } else if (activeMenu === "paper") {
      loadPaperPortfolio().catch(() => {});
      loadTradeRecommendations().catch(() => {});
      loadRecommendationPerformance().catch(() => {});
      loadLatestStrategyStability().catch(() => {});
    } else {
      loadList().catch(() => {});
    }
  }, [activeMenu, loadLatestStrategyStability, loadList, loadPaperPortfolio, loadRecommendationPerformance, loadScreening, loadTradeRecommendations]);

  React.useEffect(() => {
    if (activeMenu !== "paper" || strategyPrevalidation?.status !== "running") return undefined;

    let cancelled = false;
    let timer;
    const poll = async () => {
      try {
        const data = await request("/api/strategy-prevalidation/status");
        if (cancelled) return;
        setStrategyPrevalidation(data);
        if (data.status === "completed" || data.status === "completed_with_errors") {
          if (data.job_id && refreshedPrevalidationJobRef.current !== data.job_id) {
            refreshedPrevalidationJobRef.current = data.job_id;
            await loadTradeRecommendations();
            if (!cancelled) {
              message.success(data.status === "completed" ? "候选策略预验证完成，推荐已刷新" : "候选预验证已结束，部分标的验证失败");
            }
          }
          return;
        }
      } catch {
        if (cancelled) return;
      }
      timer = window.setTimeout(poll, 2_000);
    };
    timer = window.setTimeout(poll, 1_500);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [activeMenu, loadTradeRecommendations, message, strategyPrevalidation?.status]);

  React.useEffect(() => {
    loadDetail().catch(() => {});
  }, [loadDetail]);

  React.useEffect(() => {
    if (!detailPageOpen || !selectedCode) {
      setAiTradeDecisions([]);
      return;
    }
    loadAiTradeDecisions(selectedCode).catch(() => {});
  }, [detailPageOpen, loadAiTradeDecisions, selectedCode]);

  React.useEffect(() => {
    setBacktest(null);
  }, [selectedCode]);

  const handleRefresh = async () => {
    setRefreshing(true);
    try {
      await request("/api/stocks/refresh", {
        method: "POST",
        body: JSON.stringify({}),
      });
      await Promise.all([loadSummary(), loadList(), loadDetail(), loadScreening(), loadTradeRecommendations(), loadRecommendationPerformance()]);
      message.success("全市场快照已刷新");
    } catch (error) {
      message.error(error.message || "刷新失败");
    } finally {
      setRefreshing(false);
    }
  };

  const handleOpenDetail = React.useCallback((stockCode) => {
    setSelectedCode(stockCode);
    setBacktest(null);
    setDetailPageOpen(true);
  }, []);

  const handleCloseDetail = React.useCallback(() => {
    setDetailPageOpen(false);
    setBacktest(null);
  }, []);

  const handleSave = async () => {
    if (!selectedCode) return;
    setSaving(true);
    try {
      const values = await form.validateFields();
      await request(`/api/watchlist/${selectedCode}`, {
        method: "PUT",
        body: JSON.stringify(values),
      });
      await Promise.all([loadSummary(), loadList(), loadDetail(), loadScreening()]);
      message.success("已保存到自选");
    } catch (error) {
      if (!error?.errorFields) {
        message.error(error.message || "保存失败");
      }
    } finally {
      setSaving(false);
    }
  };

  const handleRemove = async () => {
    if (!selectedCode) return;
    setSaving(true);
    try {
      await request(`/api/watchlist/${selectedCode}`, { method: "DELETE" });
      await Promise.all([loadSummary(), loadList(), loadDetail(), loadScreening()]);
      message.success("已移除自选");
    } catch (error) {
      message.error(error.message || "删除失败");
    } finally {
      setSaving(false);
    }
  };

  const handleToggleWatchlist = async (record) => {
    try {
      if (record.in_watchlist) {
        await request(`/api/watchlist/${record.stock_code}`, { method: "DELETE" });
        message.success("已移除自选");
      } else {
        await request(`/api/watchlist/${record.stock_code}`, {
          method: "PUT",
          body: JSON.stringify({
            display_name: record.display_name ?? record.stock_name,
            notes: record.notes ?? "",
            buy_price: record.buy_price,
            take_profit_price: record.take_profit_price,
            stop_loss_price: record.stop_loss_price,
            default_trade_quantity: tradeQuantities[record.stock_code] ?? record.default_trade_quantity ?? 100,
          }),
        });
        message.success("已加入自选");
      }
      await Promise.all([loadSummary(), loadList(), loadDetail(), loadScreening()]);
    } catch (error) {
      message.error(error.message || "更新自选失败");
    }
  };

  const handlePaperOrder = async (side) => {
    if (!selectedCode) return;
    setPaperOrdering(true);
    try {
      const values = await paperForm.validateFields();
      const payload = {
        stock_code: selectedCode,
        side,
        quantity: values.quantity,
        limit_price: values.limit_price,
        note: values.note ?? "",
      };
      if (side === "buy") {
        payload.plan = {
          entry_reason: values.entry_reason,
          planned_holding_days: values.planned_holding_days,
          stop_loss_price: values.plan_stop_loss_price,
          take_profit_price: values.plan_take_profit_price,
          invalidation_condition: values.invalidation_condition,
          plan_note: values.plan_note,
        };
      }
      const fingerprint = JSON.stringify(payload);
      if (limitOrderRequest.current?.fingerprint !== fingerprint) {
        limitOrderRequest.current = { fingerprint, id: window.crypto.randomUUID() };
      }
      const order = await request("/api/paper/limit-orders", {
        method: "POST",
        body: JSON.stringify({ ...payload, request_id: limitOrderRequest.current.id }),
      });
      limitOrderRequest.current = null;
      message.success(`限价委托 #${order.id} 已提交，有效交易日 ${order.trade_date}`);
    } catch (error) {
      if (!error?.errorFields) {
        message.error(error.message || "提交限价委托失败");
      }
    } finally {
      setPaperOrdering(false);
    }
  };

  const handleQuickTrade = async (stockCode, side, quantity = 100, note = "") => {
    if (!stockCode) return;
    if (paperMarketStatus.is_open !== true) {
      message.warning(paperMarketStatus.reason || "当前不是 A 股交易时间，模拟盘不能买卖");
      return;
    }
    setPaperOrdering(true);
    try {
      const normalizedQuantity = Math.max(100, Number(quantity) || 100);
      const record =
        (detail?.snapshot?.stock_code === stockCode ? detail.snapshot : null)
        ?? items.find((item) => item.stock_code === stockCode)
        ?? screeningData.find((item) => item.stock_code === stockCode)
        ?? tradeRecommendations.find((item) => item.stock_code === stockCode)
        ?? paperPortfolio.positions.find((item) => item.stock_code === stockCode)
        ?? paperPortfolio.trades.find((item) => item.stock_code === stockCode);
      const payload = {
        stock_code: stockCode,
        side,
        quantity: normalizedQuantity,
        note,
      };
      if (side === "buy") {
        payload.plan = {
          entry_reason: record?.notes || record?.entry_reason || "快速买入观察",
          planned_holding_days: record?.planned_holding_days || 3,
          stop_loss_price: record?.stop_loss_price,
          take_profit_price: record?.take_profit_price,
          invalidation_condition: record?.invalidation_condition || "跌破止损位、承接走弱或逻辑失效",
          plan_note: note || record?.plan_note || record?.notes || "",
        };
      }
      await request("/api/paper/orders", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setSelectedCode(stockCode);
      await Promise.all([
        loadPaperPortfolio(),
        loadSummary(),
        loadList(),
        loadScreening(),
        loadTradeRecommendations(),
        selectedCode === stockCode ? loadDetail() : Promise.resolve(),
      ]);
      message.success(side === "buy" ? "模拟买入已记录" : "模拟卖出已记录");
    } catch (error) {
      message.error(error.message || "模拟交易失败");
    } finally {
      setPaperOrdering(false);
    }
  };

  const handleRunBacktest = async () => {
    if (!selectedCode) return;
    setBacktesting(true);
    try {
      const data = await request(`/api/strategy-lab/${selectedCode}`);
      setBacktest(data);
      message.success("策略样本外验证完成");
    } catch (error) {
      message.error(error.message || "策略验证失败");
    } finally {
      setBacktesting(false);
    }
  };

  const handleTradeQuantityChange = (stockCode, value) => {
    const normalized = Math.max(100, Number(value) || 100);
    setTradeQuantities((current) => ({
      ...current,
      [stockCode]: normalized,
    }));
  };

  const handleOpenReview = (trade) => {
    setReviewTarget(trade);
    reviewForm.setFieldsValue({
      exit_reason: trade.exit_reason ?? "",
      review_rating: trade.review_rating ?? undefined,
      review_summary: trade.review_summary ?? "",
      lessons_learned: trade.lessons_learned ?? "",
    });
  };

  const handleSaveReview = async () => {
    if (!reviewTarget?.plan_id) return;
    setReviewSaving(true);
    try {
      const values = await reviewForm.validateFields();
      await request(`/api/paper/plans/${reviewTarget.plan_id}/review`, {
        method: "PUT",
        body: JSON.stringify(values),
      });
      await Promise.all([loadPaperPortfolio(), loadDetail(), loadAiTradeDecisions(selectedCode)]);
      setReviewTarget(null);
      reviewForm.resetFields();
      message.success("复盘已保存");
    } catch (error) {
      if (!error?.errorFields) {
        message.error(error.message || "保存复盘失败");
      }
    } finally {
      setReviewSaving(false);
    }
  };

  const handleSaveModelSettings = React.useCallback(() => {
    const next = {
      ...draftModelSettings,
      temperature: Number(draftModelSettings.temperature ?? modelSettings.temperature ?? 0.3),
      maxTokens: Number(draftModelSettings.maxTokens ?? modelSettings.maxTokens ?? 4000),
    };
    setModelSettings(next);
    persistModelSettings(next);
    setModelSettingsOpen(false);
  }, [draftModelSettings, modelSettings.maxTokens, modelSettings.temperature]);

  const handleGenerateAiTradeDecision = async () => {
    if (!selectedCode) return;
    setAiTradeGenerating(true);
    try {
      await request(`/api/ai-trade/decisions/${selectedCode}`, {
        method: "POST",
        body: JSON.stringify({ settings: modelSettings }),
      });
      await Promise.all([loadAiTradeDecisions(selectedCode), loadDetail(), loadPaperPortfolio()]);
      message.success("AI 建议已生成");
    } catch (error) {
      message.error(error.message || "生成 AI 建议失败");
    } finally {
      setAiTradeGenerating(false);
    }
  };

  const handleApplyAiTradeDecision = async (decisionId, executeOrder = false) => {
    if (!decisionId) return;
    const actionKey = `${executeOrder ? "execute" : "apply"}-${decisionId}`;
    setAiTradeActing(actionKey);
    try {
      await request(
        `/api/ai-trade/decisions/${decisionId}/${executeOrder ? "execute" : "apply"}`,
        { method: "POST" }
      );
      await Promise.all([loadAiTradeDecisions(selectedCode), loadPaperPortfolio(), loadDetail(), loadTradeRecommendations()]);
      message.success(executeOrder ? "AI 建议已执行到模拟盘" : "AI 建议已套用到交易计划");
    } catch (error) {
      message.error(error.message || "处理 AI 建议失败");
    } finally {
      setAiTradeActing("");
    }
  };

  const handleSavePlan = async () => {
    if (!selectedCode) return;
    setPlanSaving(true);
    try {
      const values = await paperForm.validateFields([
        "entry_reason",
        "planned_holding_days",
        "plan_stop_loss_price",
        "plan_take_profit_price",
        "invalidation_condition",
        "plan_note",
      ]);
      await request(`/api/paper/plans/${selectedCode}`, {
        method: "PUT",
        body: JSON.stringify({
          entry_reason: values.entry_reason,
          planned_holding_days: values.planned_holding_days,
          stop_loss_price: values.plan_stop_loss_price,
          take_profit_price: values.plan_take_profit_price,
          invalidation_condition: values.invalidation_condition,
          plan_note: values.plan_note,
        }),
      });
      await Promise.all([loadPaperPortfolio(), loadDetail()]);
      message.success("交易计划已保存");
    } catch (error) {
      if (!error?.errorFields) {
        message.error(error.message || "保存计划失败");
      }
    } finally {
      setPlanSaving(false);
    }
  };

  const updateScreeningField = (field, value) => {
    setScreeningFilters((current) => ({
      ...current,
      [field]: value,
    }));
  };

  const renderToolbar = () => (
    <Space wrap={false} size={6}>
      <Input.Search
        allowClear
        placeholder="搜索代码或名称"
        onSearch={(value) => {
          setPage(1);
          setSearch(value);
        }}
        style={{ width: 190 }}
      />
      <Select value={sortBy} options={sortOptions} onChange={setSortBy} style={{ width: 112 }} />
      <Select
        value={sortOrder}
        options={[
          { value: "desc", label: "降序" },
          { value: "asc", label: "升序" },
        ]}
        onChange={setSortOrder}
        style={{ width: 82 }}
      />
      {activeMenu === "all" ? (
        <Space>
          <Text type="secondary">仅看自选</Text>
          <Switch
            checked={watchlistOnly}
            onChange={(checked) => {
              setPage(1);
              setWatchlistOnly(checked);
            }}
          />
        </Space>
      ) : null}
    </Space>
  );

  const pageTitle =
    activeMenu === "watch"
      ? "我的自选"
      : activeMenu === "funds"
        ? "资金榜"
      : activeMenu === "changes"
        ? "盘中异动"
      : activeMenu === "analysis"
        ? "AI分析"
        : activeMenu === "paper"
          ? "AI交易"
          : "所有股票";
  const pageSubtitle =
    activeMenu === "watch"
      ? "这里只显示你主动加入的自选股"
      : activeMenu === "funds"
        ? "1日、3日与13日趋势资金排行"
      : activeMenu === "changes"
        ? "实时异动信号与本地历史沉淀"
      : activeMenu === "analysis"
        ? ""
        : activeMenu === "paper"
          ? "默认 20000 元虚拟资金，用来训练你的交易纪律和我的研究能力"
          : "全市场实时快照与个股工作台";

  return (
    <Layout className="app-shell">
      <Sider width={148} breakpoint="lg" collapsedWidth={0} className="app-sider">
        <div className="brand-box">
          <div className="brand-icon"><LineChartOutlined /></div>
          <div>
            <Title level={5} style={{ margin: 0, color: "#0f172a" }}>
              研盘
            </Title>
            <Text type="secondary">A 股研究工作台</Text>
          </div>
        </div>
        <Menu
          mode="inline"
          selectedKeys={[activeMenu]}
          items={menuItems}
          className="side-menu"
          onClick={({ key }) => setActiveMenu(key)}
        />
      </Sider>

      <Layout>
        <Header className="top-header apple-toolbar">
          <div className="page-heading-inline">
            <Title level={4} style={{ margin: 0 }}>
              {pageTitle}
            </Title>
            {pageSubtitle ? <Text type="secondary">{pageSubtitle}</Text> : null}
          </div>
          {activeMenu !== "all" ? (
            <Button size="small" icon={<ReloadOutlined />} onClick={handleRefresh} loading={refreshing}>
              同步行情
            </Button>
          ) : null}
        </Header>

        <Content className={`page-content page-content-${activeMenu}${detailPageOpen ? " page-content-detail" : ""}`}>
          {detailPageOpen ? (
            <StockDetailPage
              activeMenu={activeMenu}
              detail={detail}
              loading={detailLoading}
              onBack={handleCloseDetail}
              onRefresh={handleRefresh}
              refreshing={refreshing}
              form={form}
              onSave={handleSave}
              onRemove={handleRemove}
              saving={saving}
              onRunBacktest={handleRunBacktest}
              backtest={backtest}
              backtesting={backtesting}
              paperForm={paperForm}
              onPaperOrder={handlePaperOrder}
              onSavePlan={handleSavePlan}
              onQuickTrade={handleQuickTrade}
              paperOrdering={paperOrdering}
              planSaving={planSaving}
              portfolio={paperPortfolio}
              modelSettings={modelSettings}
              onOpenModelSettings={() => setModelSettingsOpen(true)}
              aiTradeDecisions={aiTradeDecisions}
              aiTradeLoading={aiTradeLoading}
              aiTradeGenerating={aiTradeGenerating}
              aiTradeActing={aiTradeActing}
              onGenerateAiTradeDecision={handleGenerateAiTradeDecision}
              onApplyAiTradeDecision={(decisionId) => handleApplyAiTradeDecision(decisionId, false)}
              onExecuteAiTradeDecision={(decisionId) => handleApplyAiTradeDecision(decisionId, true)}
            />
          ) : (
            <>
              {activeMenu === "all" ? (
                <>
                  <DataHealthBar health={summary.data_health} refreshing={refreshing} onRefresh={handleRefresh} />
                  <MarketOverviewPanel summary={summary} onSelectCode={handleOpenDetail} />
                </>
              ) : null}

              {activeMenu === "analysis" ? (
                <div className="analysis-page-shell">
                  <ScreeningChatPanel
                    summary={screeningSummary}
                    data={screeningData}
                    loading={screeningLoading}
                    modelSettings={modelSettings}
                    portfolio={paperPortfolio}
                    onPick={handleOpenDetail}
                    onOpenWorkspacePanel={() => setAnalysisPanelOpen(true)}
                    onOpenSettings={() => setModelSettingsOpen(true)}
                  />
                </div>
              ) : null}
              {activeMenu === "changes" ? (
                <StockChangesPanel onSelectCode={handleOpenDetail} />
              ) : null}
              {activeMenu === "funds" ? (
                <FundRankingPanel onSelectCode={handleOpenDetail} onToggleWatchlist={handleToggleWatchlist} />
              ) : null}
              {activeMenu === "paper" ? (
                <PaperPortfolioPanel
                  portfolio={paperPortfolio}
                  loading={paperLoading}
                  recommendations={tradeRecommendations}
                  recommendationSummary={tradeRecommendationSummary}
                  recommendationLoading={tradeRecommendationLoading}
                  recommendationPerformance={recommendationPerformance}
                  performanceLoading={performanceLoading}
                  strategyStability={strategyStability}
                  strategyStabilityLoading={strategyStabilityLoading}
                  strategyPrevalidation={strategyPrevalidation}
                  onSelectCode={handleOpenDetail}
                  onOpenReview={handleOpenReview}
                  onQuickTrade={handleQuickTrade}
                  onRefreshRecommendations={loadTradeRecommendations}
                  onRefreshPerformance={loadRecommendationPerformance}
                  onRefreshPortfolio={loadPaperPortfolio}
                  onRunStrategyStability={runStrategyStability}
                />
              ) : activeMenu === "analysis" || activeMenu === "changes" || activeMenu === "funds" ? null : (
                <StockTable
                  title={pageTitle}
                  items={items}
                  total={total}
                  loading={loading}
                  page={page}
                  pageSize={pageSize}
                  onPageChange={(nextPage, nextSize) => {
                    setPage(nextPage);
                    setPageSize(nextSize);
                  }}
                  selectedCode={selectedCode}
                  onSelectCode={handleOpenDetail}
                  onToggleWatchlist={handleToggleWatchlist}
                  onQuickTrade={handleQuickTrade}
                  tradeQuantities={tradeQuantities}
                  onTradeQuantityChange={handleTradeQuantityChange}
                  showTradeActions={activeMenu === "watch"}
                  marketStatus={paperMarketStatus}
                  controls={renderToolbar()}
                />
              )}
            </>
          )}
        </Content>
      </Layout>
      <Drawer
        title="候选池与设置"
        placement="right"
        width={440}
        open={analysisPanelOpen}
        onClose={() => setAnalysisPanelOpen(false)}
        destroyOnHidden={false}
      >
        <AnalysisSidebar
          screeningPreset={screeningPreset}
          setScreeningPreset={setScreeningPreset}
          screeningFilters={screeningFilters}
          updateScreeningField={updateScreeningField}
          onRun={() => loadScreening()}
          onReset={() => {
            setScreeningPreset("momentum");
            setScreeningFilters({ ...screeningDefaults });
          }}
          screeningLoading={screeningLoading}
          summary={screeningSummary}
          data={screeningData}
          onPick={(stockCode) => {
            setAnalysisPanelOpen(false);
            handleOpenDetail(stockCode);
          }}
          onToggleWatchlist={handleToggleWatchlist}
        />
      </Drawer>
      <Modal
        title={reviewTarget ? `${reviewTarget.stock_name} 交易复盘` : "交易复盘"}
        open={Boolean(reviewTarget)}
        onCancel={() => {
          setReviewTarget(null);
          reviewForm.resetFields();
        }}
        onOk={handleSaveReview}
        okText="保存复盘"
        cancelText="取消"
        confirmLoading={reviewSaving}
        destroyOnHidden
      >
        <Form form={reviewForm} layout="vertical">
          <Form.Item label="卖出原因" name="exit_reason">
            <Input placeholder="例如：到达止盈、趋势转弱、主动止损" />
          </Form.Item>
          <Form.Item label="这笔交易评价" name="review_rating">
            <Select
              allowClear
              options={[
                { value: "good", label: "做得好" },
                { value: "ok", label: "一般" },
                { value: "bad", label: "做得差" },
              ]}
            />
          </Form.Item>
          <Form.Item label="复盘结论" name="review_summary">
            <Input.TextArea rows={3} placeholder="这笔交易的结果和关键判断是否成立" />
          </Form.Item>
          <Form.Item label="下次改进" name="lessons_learned">
            <Input.TextArea rows={3} placeholder="下次遇到同类走势时要注意什么" />
          </Form.Item>
        </Form>
      </Modal>
      <AiModelSettingsModal
        open={modelSettingsOpen}
        draftSettings={draftModelSettings}
        setDraftSettings={setDraftModelSettings}
        onCancel={() => setModelSettingsOpen(false)}
        onSave={handleSaveModelSettings}
      />
    </Layout>
  );
}
