import { Button, Card, Space, Table, Tag, Typography } from "antd";

import CompactEmpty from "./CompactEmpty";
import { colorStyle, numberText } from "../lib/formatters";

const { Text } = Typography;

const eventLabels = {
  buy: ["买入成交", "blue"],
  sell: ["卖出成交", "blue"],
  plan_created: ["创建计划", "cyan"],
  plan_updated: ["更新计划", "cyan"],
  stop_loss: ["触发止损", "red"],
  take_profit: ["达到止盈", "green"],
  plan_due: ["计划到期", "orange"],
  position_limit: ["单票仓位超限", "red"],
};

const planFields = {
  entry_reason: "建仓理由",
  planned_holding_days: "计划持有",
  stop_loss_price: "止损价",
  take_profit_price: "止盈价",
  invalidation_condition: "失效条件",
  plan_note: "备注",
};

function planValue(field, value) {
  if (value == null) return "未填写";
  if (field === "planned_holding_days") return `${value} 个交易日`;
  if (field.endsWith("_price")) return numberText(value);
  return value;
}

function EventDescription({ event }) {
  const detail = event.details ?? {};
  if (event.event_type === "buy" || event.event_type === "sell") {
    return (
      <Space direction="vertical" size={2}>
        <Space wrap>
          <Text>{detail.quantity} 股 · 成交价 {numberText(detail.price)}</Text>
          {event.event_type === "sell" && (
            <Text style={colorStyle(detail.realized_pnl)}>已实现盈亏 ¥{numberText(detail.realized_pnl)}</Text>
          )}
        </Space>
        {detail.note && <Text type="secondary">{detail.note}</Text>}
      </Space>
    );
  }
  if (event.event_type === "plan_created" || event.event_type === "plan_updated") {
    const values = event.event_type === "plan_created"
      ? Object.entries(detail).filter(([, value]) => value != null)
      : Object.entries(detail.changes ?? {});
    return (
      <Space direction="vertical" size={2}>
        {values.map(([field, value]) => (
          <Text key={field}>
            {planFields[field]} · {event.event_type === "plan_created"
              ? planValue(field, value)
              : `${planValue(field, value.before)} → ${planValue(field, value.after)}`}
          </Text>
        ))}
      </Space>
    );
  }
  let description = `现价 ${numberText(detail.price)} · 计划价 ${numberText(detail.threshold)}`;
  if (event.event_type === "plan_due") {
    description = `已过 ${detail.held_days} 个交易日 · 计划 ${detail.threshold} 个交易日`;
  } else if (event.event_type === "position_limit") {
    description = `单票占比 ${numberText(detail.position_pct)}% · 上限 ${numberText(detail.threshold)}%`;
  }
  return (
    <Space direction="vertical" size={2}>
      <Text>{description}</Text>
      {detail.quote_time && <Text type="secondary">行情时间 {detail.quote_time}</Text>}
    </Space>
  );
}

function EventTag({ type }) {
  const [label, color] = eventLabels[type] ?? [type, "default"];
  return <Tag color={color}>{label}</Tag>;
}

export default function PaperPositionTimeline({ events = [], activeRisks = [], loading, onRefresh, onSelectCode }) {
  const columns = [
    { title: "记录时间", dataIndex: "occurred_at", width: 180 },
    {
      title: "股票",
      dataIndex: "stock_code",
      width: 150,
      render: (code, event) => (
        <Button type="link" size="small" onClick={() => onSelectCode(code)}>
          {event.stock_name || code}
        </Button>
      ),
    },
    { title: "事件", dataIndex: "event_type", width: 145, render: (type) => <EventTag type={type} /> },
    { title: "详情", key: "details", render: (_, event) => <EventDescription event={event} /> },
  ];

  return (
    <Card
      variant="borderless"
      className="table-card"
      title="持仓事件时间线"
      extra={<Button size="small" onClick={onRefresh} loading={loading}>刷新</Button>}
    >
      {activeRisks.length > 0 && (
        <Space direction="vertical" size={6} style={{ marginBottom: 12 }}>
          <Text strong>待检查持仓</Text>
          {activeRisks.map((event) => (
            <Space key={event.id} wrap align="start">
              <EventTag type={event.event_type} />
              <Button type="link" size="small" onClick={() => onSelectCode(event.stock_code)}>
                {event.stock_name || event.stock_code}
              </Button>
              <EventDescription event={event} />
            </Space>
          ))}
        </Space>
      )}
      <Table
        rowKey="id"
        size="small"
        columns={columns}
        dataSource={events}
        loading={loading}
        pagination={{ pageSize: 8, hideOnSinglePage: true }}
        scroll={{ x: 680 }}
        locale={{ emptyText: <CompactEmpty description="暂无持仓事件" /> }}
      />
    </Card>
  );
}
