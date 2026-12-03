import { useEffect, useState } from "react";
import { Alert, App, Button, Card, Popover, Space, Table, Tag, Typography } from "antd";

import { request } from "../lib/api";
import CompactEmpty from "./CompactEmpty";

const { Text } = Typography;
const monitorLabels = {
  warning: ["行情或监控更新延迟", "warning"],
  running: ["盘中监控运行中", "success"],
  closed: ["休市期间暂停行情轮询", "info"],
  disabled: ["后台刷新已关闭", "info"],
  calendar_missing: ["交易日历缺失", "warning"],
};

function DayList({ label, days }) {
  if (!days.length) return null;
  return (
    <Popover
      title={label}
      content={<div style={{ maxWidth: 280, maxHeight: 160, overflowY: "auto" }}>{days.join("、")}</div>}
    >
      <Tag color="orange">{label} {days.length} 天</Tag>
    </Popover>
  );
}

export default function PaperDataStatusPanel({ onPortfolioChange }) {
  const { message } = App.useApp();
  const [monitor, setMonitor] = useState(null);
  const [monitorError, setMonitorError] = useState("");
  const [history, setHistory] = useState(null);
  const [historyError, setHistoryError] = useState("");
  const [repairing, setRepairing] = useState(null);

  useEffect(() => {
    const abort = new AbortController();
    let lastCheck;
    let inFlight = false;
    async function loadMonitor() {
      if (inFlight) return;
      inFlight = true;
      try {
        const data = await request("/api/paper/monitor", { signal: abort.signal });
        if (abort.signal.aborted) return;
        setMonitor(data);
        setMonitorError("");
        if (lastCheck && lastCheck !== data.last_checked_at && data.stocks.length) {
          onPortfolioChange();
        }
        lastCheck = data.last_checked_at;
      } catch (error) {
        if (!abort.signal.aborted) setMonitorError(error.message || "监控状态读取失败");
      } finally {
        inFlight = false;
      }
    }
    loadMonitor();
    const timer = window.setInterval(loadMonitor, 30_000);
    return () => {
      abort.abort();
      window.clearInterval(timer);
    };
  }, [onPortfolioChange]);

  useEffect(() => {
    const abort = new AbortController();
    request("/api/paper/history", { signal: abort.signal })
      .then((data) => {
        if (!abort.signal.aborted) setHistory(data);
      })
      .catch((error) => {
        if (!abort.signal.aborted) setHistoryError(error.message || "历史行情覆盖读取失败");
      });
    return () => abort.abort();
  }, []);

  async function backfill(stockCode) {
    setRepairing(stockCode);
    setHistoryError("");
    try {
      const result = await request(`/api/paper/history/${stockCode}/backfill`, { method: "POST" });
      setHistory(result.coverage);
      if (result.providers_unavailable.length) {
        message.warning(`已补 ${result.filled_days} 天，部分行情源无响应`);
      } else {
        message.success(`已补 ${result.filled_days} 天，请查看剩余缺口`);
      }
    } catch (error) {
      setHistoryError(error.message || "历史行情补齐失败");
    } finally {
      setRepairing(null);
    }
  }

  const [monitorLabel, monitorType] = monitorLabels[monitor?.status] ?? ["正在读取监控状态", "info"];
  const columns = [
    {
      title: "持仓区间",
      key: "stock",
      render: (_, row) => (
        <Space direction="vertical" size={0}>
          <Text strong>{row.stock_name} {row.stock_code}</Text>
          <Text type="secondary">{row.start_date} 至 {row.end_date}</Text>
        </Space>
      ),
    },
    {
      title: "覆盖",
      key: "coverage",
      render: (_, row) => (
        <Space wrap>
          <Text>{row.covered_days} / {row.expected_days} 个已确认交易日</Text>
          <DayList label="缺少行情" days={row.missing_dates} />
          <DayList label="行情异常" days={row.invalid_dates} />
          <DayList label="日历缺失" days={row.calendar_missing_dates} />
        </Space>
      ),
    },
    { title: "数据源", dataIndex: "sources", render: (sources) => sources.join("、") || "—" },
    {
      title: "操作",
      key: "action",
      render: (_, row) => (
        <Button
          size="small"
          loading={repairing === row.stock_code}
          disabled={repairing !== null || !(
            row.missing_dates.length || row.invalid_dates.length || row.calendar_missing_dates.length
          )}
          onClick={() => backfill(row.stock_code)}
        >
          补齐行情
        </Button>
      ),
    },
  ];

  return (
    <>
      <Card title="盘中监控" variant="borderless" className="table-card">
        <Alert
          type={monitorError ? "error" : monitorType}
          message={monitorError || monitorLabel}
          description={(
            <Space direction="vertical" size={4}>
              <Text>最近后台检查 {monitor?.last_checked_at ?? "—"} · 最近成功 {monitor?.last_success_at ?? "—"}</Text>
              {monitor?.last_error && <Text type="warning">{monitor.last_error}</Text>}
              {(monitor?.stocks ?? []).map((stock) => (
                <Text key={stock.stock_code}>
                  {stock.stock_name || stock.stock_code} · {stock.status === "stale" ? "报价延迟" : "最后盘口"}
                  {" "}{stock.quote_time ?? "无数据"}
                </Text>
              ))}
            </Space>
          )}
        />
      </Card>
      <Card title="历史行情覆盖" variant="borderless" className="table-card">
        <Space direction="vertical" size={8} style={{ width: "100%" }}>
          <Text type="secondary">检查模拟持仓期间的已结束交易日，使用不复权日 K。</Text>
          {historyError && <Alert type="error" message={historyError} />}
          <Table
            rowKey="stock_code"
            size="small"
            loading={!history && !historyError}
            dataSource={history?.items ?? []}
            columns={columns}
            pagination={{ pageSize: 6, hideOnSinglePage: true }}
            scroll={{ x: 720 }}
            locale={{ emptyText: <CompactEmpty description="没有可复盘的持仓记录" /> }}
          />
        </Space>
      </Card>
    </>
  );
}
