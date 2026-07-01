import { useEffect, useState } from "react";
import ReactECharts from "echarts-for-react";

const TRACKED_REFRESH_MS = 30000;
const LIMIT_OPTIONS = [120, 180, 240];
const ENTRY_LINE_COLOR = "#0e6d64";
const EXIT_LINE_COLOR = "#d28b26";

function formatNumber(value, digits = 2) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "-";
  }
  return Number(value).toFixed(digits);
}

function buildLineData(points, lineType, valueKey) {
  return points.map((point) => (point.active_line_type === lineType ? point[valueKey] : null));
}

function buildChartOption(symbol, bars, strategyOverlay) {
  const dates = bars.map((bar) => bar.date);
  const values = bars.map((bar) => [bar.open, bar.close, bar.low, bar.high]);
  const overlayPoints = strategyOverlay?.points ?? [];
  const entryLineData = buildLineData(overlayPoints, "entry", "entry_line");
  const exitLineData = buildLineData(overlayPoints, "exit", "exit_line");
  const entryLineName = `${strategyOverlay?.entry_window ?? 55}日高点线`;
  const exitLineName = `${strategyOverlay?.exit_window ?? 20}日低点线`;

  return {
    animation: false,
    backgroundColor: "transparent",
    grid: { left: 48, right: 20, top: 24, bottom: 48 },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "cross" },
      formatter(params) {
        const point = params?.[0];
        if (!point) {
          return "";
        }
        const bar = bars[point.dataIndex];
        const overlayPoint = overlayPoints[point.dataIndex];
        const rows = [
          `${symbol} ${bar.date}`,
          `开: ${formatNumber(bar.open)}`,
          `高: ${formatNumber(bar.high)}`,
          `低: ${formatNumber(bar.low)}`,
          `收: ${formatNumber(bar.close)}`,
          `量: ${bar.volume ?? "-"}`,
        ];
        if (overlayPoint?.active_line_type === "entry" && overlayPoint.entry_line !== null) {
          rows.push(`${entryLineName}: ${formatNumber(overlayPoint.entry_line)}`);
        }
        if (overlayPoint?.active_line_type === "exit" && overlayPoint.exit_line !== null) {
          rows.push(`${exitLineName}: ${formatNumber(overlayPoint.exit_line)}`);
        }
        return rows.join("<br/>");
      },
    },
    xAxis: {
      type: "category",
      data: dates,
      boundaryGap: true,
      axisLine: { lineStyle: { color: "#8d8173" } },
      axisLabel: { color: "#6d6054" },
    },
    yAxis: {
      scale: true,
      axisLine: { show: false },
      splitLine: { lineStyle: { color: "rgba(70, 54, 38, 0.12)" } },
      axisLabel: { color: "#6d6054" },
    },
    dataZoom: [
      { type: "inside", start: 0, end: 100 },
      { type: "slider", bottom: 8, height: 24, borderColor: "rgba(70, 54, 38, 0.1)" },
    ],
    series: [
      {
        type: "candlestick",
        data: values,
        name: "日K",
        itemStyle: {
          color: "#d1495b",
          color0: "#1f7a5c",
          borderColor: "#d1495b",
          borderColor0: "#1f7a5c",
        },
      },
      {
        type: "line",
        name: entryLineName,
        data: entryLineData,
        showSymbol: false,
        connectNulls: false,
        smooth: false,
        lineStyle: {
          width: 2,
          color: ENTRY_LINE_COLOR,
        },
      },
      {
        type: "line",
        name: exitLineName,
        data: exitLineData,
        showSymbol: false,
        connectNulls: false,
        smooth: false,
        lineStyle: {
          width: 2,
          color: EXIT_LINE_COLOR,
        },
      },
    ],
  };
}

function useTrackedData() {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;

    async function load() {
      try {
        const response = await fetch("/api/tracked");
        const payload = await response.json();
        if (!response.ok) {
          throw new Error(payload.error || `HTTP ${response.status}`);
        }
        if (!cancelled) {
          setItems(payload.items ?? []);
          setError("");
          setLoading(false);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "加载失败");
          setLoading(false);
        }
      }
    }

    load();
    const timer = window.setInterval(load, TRACKED_REFRESH_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  return { items, loading, error };
}

export default function App() {
  const { items, loading, error } = useTrackedData();
  const [keyword, setKeyword] = useState("");
  const [selectedSymbol, setSelectedSymbol] = useState("");
  const [bars, setBars] = useState([]);
  const [strategyOverlay, setStrategyOverlay] = useState(null);
  const [barsError, setBarsError] = useState("");
  const [barsLoading, setBarsLoading] = useState(false);
  const [limit, setLimit] = useState(120);

  const filteredItems = (() => {
    const normalized = keyword.trim().toLowerCase();
    if (!normalized) {
      return items;
    }
    return items.filter((item) => {
      return (
        item.symbol.toLowerCase().includes(normalized) ||
        (item.name || "").toLowerCase().includes(normalized)
      );
    });
  })();

  useEffect(() => {
    if (!filteredItems.length) {
      setSelectedSymbol("");
      return;
    }
    if (!filteredItems.some((item) => item.symbol === selectedSymbol)) {
      setSelectedSymbol(filteredItems[0].symbol);
    }
  }, [filteredItems, selectedSymbol]);

  useEffect(() => {
    if (!selectedSymbol) {
      setBars([]);
      setStrategyOverlay(null);
      return;
    }

    let cancelled = false;
    async function loadBars() {
      try {
        setBarsLoading(true);
        const response = await fetch(`/api/bars/${encodeURIComponent(selectedSymbol)}?limit=${limit}`);
        const payload = await response.json();
        if (!response.ok) {
          throw new Error(payload.error || `HTTP ${response.status}`);
        }
        if (!cancelled) {
          setBars(payload.bars ?? []);
          setStrategyOverlay(payload.strategy_overlay ?? null);
          setBarsError("");
        }
      } catch (err) {
        if (!cancelled) {
          setBars([]);
          setStrategyOverlay(null);
          setBarsError(err instanceof Error ? err.message : "K线加载失败");
        }
      } finally {
        if (!cancelled) {
          setBarsLoading(false);
        }
      }
    }

    loadBars();
    const timer = window.setInterval(loadBars, TRACKED_REFRESH_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [selectedSymbol, limit]);

  const selectedItem = filteredItems.find((item) => item.symbol === selectedSymbol) || null;
  const chartOption = buildChartOption(selectedSymbol, bars, strategyOverlay);
  const chartStatusText = strategyOverlay?.current_label || "历史数据不足";

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="sidebar-head">
          <p className="eyebrow">Tracking Board</p>
          <h1>跟踪标的</h1>
          <p className="muted">候选池 + 持仓并集</p>
        </div>

        <label className="search-box">
          <span>搜索</span>
          <input
            type="search"
            placeholder="代码 / 名称"
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
          />
        </label>

        <div className="symbol-list">
          {loading ? <div className="empty-state">加载中...</div> : null}
          {!loading && error ? <div className="empty-state">{error}</div> : null}
          {!loading && !error && !filteredItems.length ? <div className="empty-state">没有匹配标的</div> : null}
          {!loading && !error
            ? filteredItems.map((item) => (
                <button
                  key={item.symbol}
                  className={`symbol-item ${item.symbol === selectedSymbol ? "is-active" : ""}`}
                  onClick={() => setSelectedSymbol(item.symbol)}
                  type="button"
                >
                  <div className="symbol-item-header">
                    <strong>{item.symbol}</strong>
                    <span className="badge">{item.position_shares > 0 ? "持仓" : "观察"}</span>
                  </div>
                  <div className="symbol-item-name">{item.name || "未命名标的"}</div>
                  <div className="symbol-item-footer">
                    <span>{item.latest_trade_date || "无日线"}</span>
                    <span>{item.latest_close ? formatNumber(item.latest_close) : "-"}</span>
                  </div>
                </button>
              ))
            : null}
        </div>
      </aside>

      <main className="content">
        <section className="hero-card">
          <div>
            <p className="eyebrow">{selectedItem?.symbol || "未选择"}</p>
            <h2>{selectedItem?.name || "请选择左侧标的"}</h2>
          </div>
          <div className="meta-grid">
            <div className="meta-chip">来源: {selectedItem?.tracked_sources?.join(", ") || "-"}</div>
            <div className="meta-chip">原因: {selectedItem?.reason || "-"}</div>
            <div className="meta-chip">持仓股数: {selectedItem?.position_shares ?? 0}</div>
            <div className="meta-chip">成本价: {selectedItem ? formatNumber(selectedItem.avg_cost) : "-"}</div>
            <div className="meta-chip">策略状态: {selectedItem?.strategy_status || "FLAT"}</div>
            <div className="meta-chip">最新交易日: {selectedItem?.latest_trade_date || "-"}</div>
          </div>
        </section>

        <section className="chart-card">
          <div className="section-head">
            <div>
              <p className="eyebrow">Daily K</p>
              <h3>日 K 图</h3>
              <p className="chart-status-text">{chartStatusText}</p>
            </div>
            <div className="toolbar">
              {LIMIT_OPTIONS.map((value) => (
                <button
                  key={value}
                  className={`range-btn ${value === limit ? "is-active" : ""}`}
                  onClick={() => setLimit(value)}
                  type="button"
                >
                  {value}
                </button>
              ))}
            </div>
          </div>

          {barsLoading ? <div className="empty-state">K线加载中...</div> : null}
          {!barsLoading && barsError ? <div className="empty-state">{barsError}</div> : null}
          {!barsLoading && !barsError && !bars.length ? <div className="empty-state">暂无 K 线数据</div> : null}
          {!barsLoading && !barsError && bars.length ? (
            <ReactECharts option={chartOption} style={{ height: "560px", width: "100%" }} notMerge lazyUpdate />
          ) : null}
        </section>
      </main>
    </div>
  );
}
