import { useEffect, useState } from "react";
import { Alert, App, Button, Card, Select, Space, Table, Tag, Typography } from "antd";

import { request } from "../lib/api";
import { colorStyle, numberText, percentText } from "../lib/formatters";
import CompactEmpty from "./CompactEmpty";

const { Text } = Typography;
const actionLabels = { buy: ["买入建议", "green"], watch: ["观察", "gold"], skip: ["跳过", "default"] };
const noticeLabels = {
  flagged: "标题命中风险词", checked: "近期标题未命中", stale: "公告缓存已过期", unchecked: "公告待核验",
};

function relative(value) {
  return value == null ? "—" : `${value > 0 ? "+" : ""}${numberText(value)} 个百分点`;
}

export default function SelectionResearchPanel({ latestRunId, onRegenerate, onSelectCode }) {
  const { message } = App.useApp();
  const [runId, setRunId] = useState(null);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    const abort = new AbortController();
    const suffix = runId == null ? "" : `?run_id=${runId}`;
    request(`/api/ai-trade/research${suffix}`, { signal: abort.signal })
      .then((result) => {
        if (!abort.signal.aborted) {
          setData(result);
          setError("");
        }
      })
      .catch((failure) => {
        if (!abort.signal.aborted) setError(failure.message || "无法读取选股留档");
      });
    return () => abort.abort();
  }, [runId, latestRunId]);

  async function refresh() {
    setRefreshing(true);
    try {
      const result = await request("/api/ai-trade/research/refresh", { method: "POST" });
      setRunId(null);
      await onRegenerate();
      const text = `已缓存 ${result.classified_stocks} 只行业分类，更新 ${result.notice_codes_updated} 只公告`;
      if (result.industry_error || result.notice_codes_failed.length) {
        message.warning(`${text}，部分来源暂不可用`);
      } else {
        message.success(text);
      }
    } catch (failure) {
      message.error(failure.message || "证据更新失败");
    } finally {
      setRefreshing(false);
    }
  }

  const summary = data?.research ?? {};
  const cohorts = data?.comparison ?? {};
  const columns = [
    {
      title: "候选",
      dataIndex: "stock_name",
      render: (name, row) => <Button size="small" type="link" onClick={() => onSelectCode(row.stock_code)}>{name} {row.stock_code}</Button>,
    },
    {
      title: "行业与相对强度",
      key: "industry",
      render: (_, { research }) => (
        <Space direction="vertical" size={0}>
          <Text>
            {research.industry ?? "行业未归类"}
            {research.industry_change_pct != null && ` · ${percentText(research.industry_change_pct)}（${research.industry_sample_count} 只）`}
          </Text>
          <Text type="secondary" style={colorStyle(research.relative_market_pp)}>
            对沪深300 {relative(research.relative_market_pp)} · 对行业 {relative(research.relative_industry_pp)}
          </Text>
          {research.industry_position_pct != null && (
            <Text type="secondary">已有同业仓位 {numberText(research.industry_position_pct)}%</Text>
          )}
        </Space>
      ),
    },
    {
      title: "公告",
      key: "notice",
      render: (_, { research }) => (
        <Space size={1} direction="vertical">
          <Tag color={research.notice_hold ? "red" : "default"}>{noticeLabels[research.notice_status]}</Tag>
          {research.notice_matches.slice(0, 2).map((notice) => (
            <Text key={`${notice.notice_date}-${notice.title}`} type="secondary">
              {notice.notice_date} {notice.url
                ? <a href={notice.url} target="_blank" rel="noreferrer">{notice.title}</a>
                : notice.title}
            </Text>
          ))}
        </Space>
      ),
    },
    {
      title: "本轮判断",
      key: "decision",
      render: (_, row) => (
        <Space direction="vertical" size={1}>
          <Tag color={actionLabels[row.decision.action][1]}>{actionLabels[row.decision.action][0]}</Tag>
          <Text>{row.decision.reason}</Text>
          <Text type="secondary">原规则 {actionLabels[row.baseline.action][0]}</Text>
        </Space>
      ),
    },
  ];

  return (
    <Card
      title="选股证据与留档"
      variant="borderless"
      className="table-card"
      loading={!data && !error}
      extra={<Button size="small" onClick={refresh} loading={refreshing}>更新研究证据</Button>}
    >
      <Space direction="vertical" size={10} style={{ width: "100%" }}>
        {error && <Alert type="error" message={error} />}
        {data?.runs?.length > 0 && (
          <Space wrap>
            <Select
              aria-label="选股留档批次"
              value={runId ?? "latest"}
              onChange={(value) => setRunId(value === "latest" ? null : value)}
              options={[
                { value: "latest", label: "最新一轮" },
                ...data.runs.map((item) => ({
                  value: item.id, label: `#${item.id} · ${new Date(item.created_at).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" })}`,
                })),
              ]}
              style={{ minWidth: 210 }}
            />
            <Text type="secondary">初筛候选 {summary.evaluated_count ?? 0} 只 · 行业映射 {summary.classified_stocks ?? 0} 只</Text>
            {summary.industry_cap_pct > 0 && <Text type="secondary">建议单行业上限 {summary.industry_cap_pct}%</Text>}
          </Space>
        )}
        {(summary.industry_positions ?? []).length > 0 && (
          <Space wrap>
            {(summary.industry_positions ?? []).map((row) => (
              <Tag key={`${row.classification}-${row.industry}`}>{row.industry} {numberText(row.weight_pct)}%</Tag>
            ))}
          </Space>
        )}
        {summary.unclassified_position_pct > 0 && (
          <Text type="warning">未归类持仓占比 {numberText(summary.unclassified_position_pct)}%</Text>
        )}
        {summary.evaluated_count === 0 && (summary.market_gate_reasons ?? []).length > 0 && (
          <Alert type="warning" message={summary.market_gate_reasons.join("；")} />
        )}
        <Table
          rowKey="stock_code"
          columns={columns}
          dataSource={data?.candidates ?? []}
          size="small"
          pagination={{ pageSize: 8, hideOnSinglePage: true }}
          scroll={{ x: 820 }}
          locale={{ emptyText: <CompactEmpty description="暂无本轮候选留档" /> }}
        />
        <Text strong>买入信号五日对照</Text>
        <Text type="secondary">同一股票、同一信号日只计一次。比较下一交易日开盘到第五个交易日收盘的涨跌。</Text>
        <Space wrap>
          {[["baseline", "原规则"], ["research", "加入研究证据"]].map(([key, label]) => (
            <Tag key={key}>
              {label} · 已观察 {cohorts[key]?.observed ?? 0}/{cohorts[key]?.signals ?? 0}
              {" · "}平均 {percentText(cohorts[key]?.avg_return_pct)}
            </Tag>
          ))}
        </Space>
      </Space>
    </Card>
  );
}
