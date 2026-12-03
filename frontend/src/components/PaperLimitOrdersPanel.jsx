import { useCallback, useEffect, useRef, useState } from "react";
import { App, Button, Card, Popconfirm, Space, Table, Tag, Typography } from "antd";

import { request } from "../lib/api";
import { numberText } from "../lib/formatters";
import CompactEmpty from "./CompactEmpty";

const { Text } = Typography;
const statusLabels = {
  pending: ["待成交", "blue"],
  filled: ["已成交", "green"],
  cancelled: ["已撤单", "default"],
  expired: ["已过期", "default"],
};

export default function PaperLimitOrdersPanel({ onPortfolioChange, onSelectCode }) {
  const { message } = App.useApp();
  const [items, setItems] = useState([]);
  const [error, setError] = useState("");
  const [cancelling, setCancelling] = useState(null);
  const latestFill = useRef(null);
  const loadSequence = useRef(0);

  const load = useCallback(async () => {
    const sequence = ++loadSequence.current;
    try {
      const data = await request("/api/paper/limit-orders");
      if (sequence !== loadSequence.current) return;
      const orders = data.items ?? [];
      const fill = Math.max(0, ...orders.map((order) => order.fill_trade_id ?? 0));
      if (fill > (latestFill.current ?? 0)) {
        onPortfolioChange();
      }
      latestFill.current = fill;
      setItems(orders);
      setError("");
    } catch (failure) {
      if (sequence === loadSequence.current) setError(failure.message || "无法读取委托");
    }
  }, [onPortfolioChange]);

  useEffect(() => {
    load();
    const timer = window.setInterval(load, 15_000);
    return () => {
      loadSequence.current++;
      window.clearInterval(timer);
    };
  }, [load]);

  async function cancel(order) {
    setCancelling(order.id);
    try {
      await request(`/api/paper/limit-orders/${order.id}`, { method: "DELETE" });
      await load();
      message.success("已撤单");
    } catch (failure) {
      message.error(failure.message || "撤单失败");
      await load();
    } finally {
      setCancelling(null);
    }
  }

  const columns = [
    {
      title: "委托",
      key: "order",
      render: (_, order) => (
        <Space direction="vertical" size={0}>
          <Button type="link" size="small" onClick={() => onSelectCode(order.stock_code)}>
            {order.stock_name} {order.stock_code}
          </Button>
          <Text>{order.side === "buy" ? "买入" : "卖出"} {order.quantity} 股 · 限价 {numberText(order.limit_price)}</Text>
        </Space>
      ),
    },
    {
      title: "提交 / 有效日",
      key: "time",
      render: (_, order) => (
        <Space direction="vertical" size={0}>
          <Text>{order.submitted_at}</Text>
          {order.signal_time && order.signal_time !== order.submitted_at && (
            <Text type="secondary">信号 {order.signal_time}</Text>
          )}
          <Text type="secondary">有效日 {order.trade_date}</Text>
        </Space>
      ),
    },
    {
      title: "状态",
      key: "status",
      render: (_, order) => {
        const [label, color] = statusLabels[order.status];
        return (
          <Space direction="vertical" size={2}>
            <Tag color={color}>{label}</Tag>
            <Text>{order.last_reason}</Text>
            {order.quote_time && (
              <Text type="secondary">
                盘口 {order.quote_time}{order.quote_price != null ? ` · ${numberText(order.quote_price)}` : ""}
              </Text>
            )}
            {order.fill_price != null && <Text>成交价 {numberText(order.fill_price, 4)}</Text>}
          </Space>
        );
      },
    },
    {
      title: "操作",
      key: "actions",
      render: (_, order) => order.status === "pending" && (
        <Popconfirm title="撤销这笔模拟委托？" onConfirm={() => cancel(order)} okText="撤单" cancelText="返回">
          <Button size="small" loading={cancelling === order.id}>撤单</Button>
        </Popconfirm>
      ),
    },
  ];

  return (
    <Card
      variant="borderless"
      className="table-card"
      title="模拟限价委托"
      extra={<Button size="small" onClick={load}>刷新</Button>}
    >
      {error && <Text type="danger">{error}</Text>}
      <Table
        rowKey="id"
        size="small"
        dataSource={items}
        columns={columns}
        pagination={{ pageSize: 8, hideOnSinglePage: true }}
        scroll={{ x: 650 }}
        locale={{ emptyText: <CompactEmpty description="从股票详情提交限价委托" /> }}
      />
    </Card>
  );
}
