import { useEffect, useRef, useState } from "react";
import { Alert, Button, Card, Space, Table, Typography } from "antd";
import { createChart, LineSeries } from "lightweight-charts";

import { request } from "../lib/api";
import { colorStyle, numberText, percentText } from "../lib/formatters";
import CompactEmpty from "./CompactEmpty";

const { Text } = Typography;
const ruleLabels = { instant: "即时模拟", "book-v1": "限价撮合 v1", mixed: "混合口径" };

function returnSeries(marks, field, anchor) {
  const values = marks.map((row) => row[field] == null
    ? { time: row.trade_date }
    : { time: row.trade_date, value: row[field] });
  return anchor && values.some((row) => row.value != null) ? [{ time: anchor, value: 0 }, ...values] : values;
}

function EquityChart({ marks, anchor }) {
  const host = useRef(null);

  useEffect(() => {
    const chart = createChart(host.current, {
      autoSize: true,
      height: 224,
      layout: { textColor: "#505660", background: { color: "#fff" } },
    });
    const nav = chart.addSeries(LineSeries, { color: "#1677ff", priceFormat: { type: "custom", formatter: percentText } });
    const benchmark = chart.addSeries(LineSeries, { color: "#ad6800", priceFormat: { type: "custom", formatter: percentText } });
    nav.setData(returnSeries(marks, "account_return_pct", anchor));
    benchmark.setData(returnSeries(marks, "benchmark_return_pct", anchor));
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [marks, anchor]);

  return <div ref={host} role="img" aria-label="模拟账户与沪深300累计收益曲线" />;
}

function Metric({ label, value, money = false }) {
  return (
    <Card variant="borderless" className="compact-metric-card">
      <div className="compact-metric-row">
        <Text type="secondary">{label}</Text>
        <Text strong style={colorStyle(value)}>
          {money ? (value != null ? `¥${numberText(value)}` : "—") : percentText(value)}
        </Text>
      </div>
    </Card>
  );
}

const groupColumns = [
  { title: "分组", dataIndex: "group", render: (group) => ruleLabels[group] ?? group },
  { title: "已完成持仓", dataIndex: "closed_count" },
  { title: "胜率", dataIndex: "win_rate_pct", render: percentText },
  { title: "净盈亏", dataIndex: "net_pnl", render: (value) => <Text style={colorStyle(value)}>¥{numberText(value)}</Text> },
  { title: "费用", dataIndex: "fees", render: (value) => `¥${numberText(value)}` },
];

const contributionColumns = [
  { title: "股票", dataIndex: "stock_name", render: (name, row) => name || row.stock_code },
  { title: "持有区间", render: (_, row) => `${row.entry_date} 至 ${row.exit_date}` },
  { title: "成交口径", dataIndex: "matching_rule", render: (rule) => ruleLabels[rule] ?? rule },
  { title: "建仓市况", dataIndex: "entry_regime" },
  { title: "净盈亏", dataIndex: "net_pnl", render: (value) => <Text style={colorStyle(value)}>¥{numberText(value)}</Text> },
  { title: "占账户已实现盈利", dataIndex: "contribution_pct", render: percentText },
];

export default function PaperPerformancePanel({ latestTradeId }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const requestSequence = useRef(0);

  useEffect(() => {
    const abort = new AbortController();
    const sequence = ++requestSequence.current;
    request("/api/paper/performance", { signal: abort.signal })
      .then((response) => {
        if (!abort.signal.aborted && sequence === requestSequence.current) {
          setData(response);
          setError("");
        }
      })
      .catch((failure) => {
        if (!abort.signal.aborted && sequence === requestSequence.current) setError(failure.message);
      });
    return () => abort.abort();
  }, [latestTradeId]);

  async function refreshBenchmark() {
    const sequence = ++requestSequence.current;
    setRefreshing(true);
    setError("");
    try {
      const response = await request("/api/paper/performance/benchmark/refresh", { method: "POST" });
      if (sequence === requestSequence.current) setData(response);
    } catch (failure) {
      if (sequence === requestSequence.current) setError(failure.message || "同步基准失败");
    } finally {
      setRefreshing(false);
    }
  }

  const account = data?.account ?? {};
  const benchmark = data?.benchmark ?? {};
  const marks = data?.series ?? [];
  return (
    <>
      <Card
        title="账户净值与基准"
        variant="borderless"
        className="table-card"
        loading={!data && !error}
        extra={<Button size="small" onClick={refreshBenchmark} loading={refreshing}>同步基准</Button>}
      >
        {error && <Alert type="error" message={error} style={{ marginBottom: 12 }} />}
        {marks.length > 0 ? (
          <Space direction="vertical" size={10} style={{ width: "100%" }}>
            <div className="paper-stat-grid compact-strip">
              <Metric label="账户累计收益" value={account.return_pct} />
              <Metric label={benchmark.name} value={benchmark.return_pct} />
              <Card variant="borderless" className="compact-metric-card">
                <div className="compact-metric-row">
                  <Text type="secondary">超额收益</Text>
                  <Text strong style={colorStyle(benchmark.excess_pp)}>
                    {benchmark.excess_pp == null ? "—" : `${numberText(benchmark.excess_pp)} 个百分点`}
                  </Text>
                </div>
              </Card>
              <Metric label={account.drawdown_is_partial ? "已覆盖日回撤" : "日末最大回撤"} value={account.max_drawdown_pct} />
              <Metric label="累计交易费用" value={account.total_fees} money />
              <Metric label="已实现盈亏" value={account.realized_pnl} money />
            </div>
            <Text type="secondary">
              {account.start_date} 至 {account.end_date} · 按日末估值 · 沪深300以建仓前一交易日收盘为基准
            </Text>
            {account.drawdown_is_partial && (
              <Alert type="warning" message={`缺少估值 ${account.missing_mark_days} 个交易日，交易日历缺失 ${account.missing_calendar_days} 天。`} />
            )}
            {benchmark.covered_days < account.completed_days && (
              <Text type="secondary">基准覆盖 {benchmark.covered_days} / {account.completed_days} 个交易日</Text>
            )}
            <Space>
              <Text style={{ color: "#1677ff" }}>模拟账户</Text>
              <Text style={{ color: "#ad6800" }}>{benchmark.name}</Text>
            </Space>
            <EquityChart marks={marks} anchor={account.anchor_date} />
          </Space>
        ) : !error ? <CompactEmpty description="首笔成交后的交易日收盘后生成净值" /> : null}
      </Card>
      {data && (
        <Card title="模拟成交绩效与归因" variant="borderless" className="table-card">
          <Space direction="vertical" size={12} style={{ width: "100%" }}>
            <Text type="secondary">一只股票从建仓到清仓算一笔，净盈亏已计入费用。</Text>
            <Table rowKey="group" size="small" columns={groupColumns} dataSource={data.by_execution} pagination={false} />
            {data.orders.map((row) => (
              <Text key={row.matching_rule}>
                {ruleLabels[row.matching_rule] ?? row.matching_rule} · 已结束委托成交率 {percentText(row.fill_rate_pct)}
                {" · "}成交 {row.filled} · 撤单 {row.cancelled} · 过期 {row.expired} · 待成交 {row.pending}
              </Text>
            ))}
            {data.by_market_regime.length > 0 && (
              <>
                <Text strong>按建仓前市况</Text>
                <Table rowKey="group" size="small" columns={groupColumns} dataSource={data.by_market_regime} pagination={false} />
              </>
            )}
            <Text strong>已清仓交易贡献</Text>
            <Table
              rowKey="id"
              size="small"
              columns={contributionColumns}
              dataSource={data.closed_positions}
              pagination={{ pageSize: 6, hideOnSinglePage: true }}
              scroll={{ x: 650 }}
              locale={{ emptyText: <CompactEmpty description="暂无已清仓交易" /> }}
            />
          </Space>
        </Card>
      )}
    </>
  );
}
