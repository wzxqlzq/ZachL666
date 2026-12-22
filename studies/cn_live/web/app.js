"use strict";
const $ = (id) => document.getElementById(id);
const pages = { home: "账户总览", watch: "本周入选", positions: "当前持仓", trades: "交易记录" };
const states = { pending: "待确认", confirmed: "已确认", skipped: "未成交" };
const paths = {
  in: "M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
  out: "M12 15V3M7 8l5-5 5 5M4 15v5h16v-5",
  tune: "M3 7h4m4 0h10M3 17h10m4 0h4M11 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0M17 17a2 2 0 1 1-4 0 2 2 0 1 1 4 0",
  eye: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  hide: "m3 3 18 18M9 5q8-2 13 7l-3 4M6 6l-4 6q4 8 14 6M10 10l4 4",
  refresh: "M20 11A8 8 0 1 0 18 18M20 4v7h-7",
  plus: "M12 5v14M5 12h14",
  close: "M6 6l12 12M6 18 18 6",
  sync: "M5 7h12V4l4 4-4 4V9H5M19 17H7v3l-4-4 4-4v3h12",
  bag: "M3 7h18v13H3zM8 7V4h8v3M3 12h18M10 12v2h4v-2",
  wallet: "M20 10V6H5a2 2 0 0 1 0-4h12v4M3 4v14a2 2 0 0 0 2 2h15v-4M21 10h-6a3 3 0 0 0 0 6h6zM16 13h.1",
  chart: "M4 3v17h17M8 14l4-5 4 3 5-7",
  pie: "M10 3a9 9 0 1 0 11 11H10ZM14 3v7h7a9 9 0 0 0-7-7",
  order: "M9 5H5v16h14V5h-4M9 3h6v4H9zM9 12h6M9 16h4",
  check: "M21 12a9 9 0 1 1-9-9 9 9 0 0 1 9 9Zm-13 0 3 3 5-6",
  clock: "M21 12a9 9 0 1 1-9-9 9 9 0 0 1 9 9Zm-9-5v5l3 2",
};
function icon(k, n = 18) {
  return `<svg width="${n}" height="${n}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[k]}"/></svg>`;
}
function empty(type, title, note, action = "") {
  return `<div class="empty"><svg viewBox="0 0 96 84" aria-hidden="true" fill="none">
  <ellipse cx="48" cy="75" rx="34" ry="5" fill="#eef5f5"/><circle cx="47" cy="41" r="35" fill="#eff8f5"/>
  <path d="M12 27h8m-4-4v8m60-18h6m-3-3v6M7 55h4" stroke="#79b8ad" stroke-linecap="round" stroke-width="2"/>
  ${type === "positions" ? `<g stroke="#479f90" stroke-width="2" stroke-linejoin="round"><path d="m18 51 30-16 30 16-30 16z" fill="#b8e1d8"/><path d="m18 41 30-16 30 16-30 16z" fill="#ddf2ed"/><path d="m18 31 30-16 30 16-30 16z" fill="#fff"/><path d="m37 32 8-5 6 3 8-5" stroke-width="2.5"/></g>` : `<g stroke-width="2"><path d="M28 15h35q5 0 5 5v43q0 5-5 5H28q-5 0-5-5V20q0-5 5-5Z" fill="#c2e6df" stroke="#78b6ac"/><rect x="28" y="19" width="35" height="44" rx="3" fill="white"/><rect x="36" y="11" width="19" height="10" rx="4" fill="#72bbad"/><path d="M35 32h20M35 41h16M35 50h10" stroke="#98c9c1" stroke-linecap="round"/><circle cx="65" cy="56" r="14" fill="#258e7a" stroke="white"/><path d="m59 56 4 4 8-9" stroke="white" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></g>`}
  </svg><strong>${title}</strong><p>${note}</p>${action}</div>`;
}
let state,
  page,
  filter = "all",
  hidden = localStorage.getItem("mask") === "1",
  revision = 0,
  toastTimer,
  modal,
  busy = false;
const esc = (x) =>
  String(x).replace(
    /[<>&"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
const fmt = (v, n = 2, max = n) =>
  Number(v).toLocaleString("zh-CN", { minimumFractionDigits: n, maximumFractionDigits: max });
const price = (x) => fmt(x / 10000, 2, 4);
const money = (v, sign = false) => (hidden ? "••••" : (sign && v > 0 ? "+" : "") + fmt(v / 10000));
const qty = (n) => (hidden ? "••" : fmt(n, 0));
const color = (v) => (v > 0 ? "up" : v < 0 ? "down" : "");
const pct = (v) => (v > 0 ? "+" : "") + fmt(v) + "%";
const label = (s) => esc(state.market[s].name);
const code = (s) => s.slice(0, 6);
const name = (s) => `${label(s)} <small>${code(s)}</small>`;
const badge = (status) => `<span class="pill ${status}">${states[status]}</span>`;
const direction = (t) => (t.side === "BUY" ? '<b class="up">买入</b>' : '<b class="down">卖出</b>');
const pending = () => state.trades.filter((t) => t.status === "pending");
const stock = (s, rank) =>
  `<div class="stock">${rank ? `<span class="rank">${String(rank).padStart(2, "0")}</span>` : ""}<button data-do="detail" data-key="${s}">${name(s)}</button></div>`;
const btn = (action, key, text, style = "link") =>
  `<button type="button" class="${style}" data-do="${action}" data-key="${key}">${text}</button>`;
function spark(w) {
  const seq = w.curve,
    low = Math.min(...seq),
    span = Math.max(...seq) - low || 1;
  const coords = seq
    .map(
      (v, i) => `${((i / (seq.length - 1)) * 100).toFixed(1)},${(30 - (25 * (v - low)) / span).toFixed(1)}`,
    )
    .join(" ");
  const c = seq.at(-1) >= seq[0] ? "#df4757" : "#008c74";
  const id = "trend" + code(w.symbol) + ($("dialog").open ? "" : "table");
  return `<svg class="trend" viewBox="0 0 100 36" preserveAspectRatio="none" role="img" aria-label="近20个交易日收盘价走势">
  <defs><linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1"><stop stop-color="${c}" stop-opacity=".17"/><stop offset="1" stop-color="${c}" stop-opacity=".01"/></linearGradient></defs>
  <polygon points="0,36 ${coords} 100,36" fill="url(#${id})"/><polyline points="${coords}" fill="none" stroke="${c}" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/></svg>`;
}
const flows = { deposit: "资金转入", withdraw: "资金转出", calibrate: "资金校准", BUY: "买入", SELL: "卖出" };
let flowFilter = "all";
const cashValue = (v, sign = false) =>
  v == null ? "—" : hidden ? "••••" : (sign && v > 0 ? "+" : "") + price(v);
function metrics() {
  let mesh = "";
  for (let j = 0; j < 27; j++)
    mesh += `<path d="M0 ${177 + j * 4} Q 125 ${180 - j * 5} 263 ${113 + j * 1.7} T 550 ${-32 + j * 6}"/>`;
  const f = state.funds;
  const unset = f?.cash == null;
  const manage = !f
    ? "正在更新账本"
    : page === "funds"
      ? "按已确认成交计算"
      : unset
        ? btn("fund", "calibrate", "首次校准 ›", "fund-link")
        : '<a href="#funds" class="fund-link">管理资金 ›</a>';
  const stats = [
    ["wallet", "assets", "总资产", f?.assets, unset ? "请先校准现金" : "可用现金 + 持仓市值"],
    ["bag", "cash", "可用现金", f?.cash, manage],
    ["pie", "value", "持仓市值", state.value, `持仓盈亏 ${money(state.unrealized, true)}`],
    ["chart", "pnl", "累计盈亏", state.total, `已实现盈亏 ${money(state.realized, true)}`],
  ];
  return `<section class="metrics" aria-label="资产概览"><svg class="mesh" aria-hidden="true" viewBox="0 0 510 180" preserveAspectRatio="none" fill="none" stroke="#7dd6bc" stroke-width=".8">${mesh}</svg>${stats.map(([i, id, k, v, m]) => `<div class="metric"><div class="top">${icon(i, 17)}${k}（元）</div><b data-metric="${id}" class="num ${id === "pnl" && !hidden ? color(v) : ""}">${v == null ? "未校准" : money(v, id === "pnl")}</b><small>${m}</small></div>`).join("")}</section>`;
}
function fundsPanel() {
  const f = state.funds;
  const unset = f.cash == null;
  const trades = new Map(state.trades.map((t) => [t.id, t]));
  const entries = f.history.filter(
    (row) => flowFilter === "all" || row.kind === flowFilter || (flowFilter === "trade" && row.trade_id),
  );
  const hint = unset
    ? "先确认已有持仓，再按券商当前可用现金校准。" +
      (f.history.length ? "" : "空账户也可以从第一笔转入开始。")
    : "只记录已完成的资金变动，不会发起银行转账。转入、转出和校准均不计入交易盈亏。";
  function fundButton(kind, iconName, disabled, primary) {
    return `<button type="button" class="${primary ? "primary" : "outline"}" data-do="fund" data-key="${kind}" ${disabled ? "disabled" : ""}>${icon(iconName)}${flows[kind]}</button>`;
  }
  const actions = `<div class="fund-actions">
    ${fundButton("deposit", "in", unset && f.history.length, !unset)}
    ${fundButton("withdraw", "out", unset || f.cash === 0, false)}
    ${fundButton("calibrate", "tune", false, unset)}
  </div>`;
  const totals = [
    ["累计转入", f.deposits],
    ["累计转出", f.withdrawals],
    ["净转入", f.net],
  ];
  function record(row) {
    const t = trades.get(row.trade_id);
    const initial = row.delta == null;
    const note = t
      ? `${label(t.symbol)} ${code(t.symbol)} · ${qty(t.qty)} 股 × ${price(t.price)} 元 · 费用 ${money(t.fee)} 元`
      : hidden
        ? "••••"
        : esc(row.note || "—");
    return `<tr><td><span class="pill ${row.kind}">${initial ? "首次校准" : flows[row.kind]}</span></td>
    <td class="flow-time">${esc(row.created.slice(0, 19).replace("T", " "))}</td>
    <td class="flow-delta">${cashValue(row.delta, true)}</td>
    <td class="flow-cash">${cashValue(row.balance)}</td>
    <td class="flow-note">${note}</td></tr>`;
  }
  return `${metrics()}<section class="card funds-summary"><div class="fund-row"><div class="fund-totals">${totals.map(([k, v]) => `<div><small>${k}（元）</small><strong>${money(v)}</strong></div>`).join("")}</div>${actions}</div>
    <p class="strip">${hint}</p></section>
    <section class="card">${heading("资金流水", entries.length, '<span class="note">按入账时间倒序</span>')}
    <div class="tabs">${Object.entries({
      all: "全部",
      deposit: "转入",
      withdraw: "转出",
      calibrate: "校准",
      trade: "买卖",
    })
      .map(([k, v]) => btn("flowFilter", k, v, flowFilter === k ? "active" : ""))
      .join("")}</div>
    ${!entries.length ? empty("orders", "暂无相关资金流水", f.history.length ? "请选择其他类型查看" : "转入、转出、校准和已确认的买卖都会记录在这里") : `<div class="scroll"><table><thead><tr><th>类型</th><th>入账时间</th><th>现金变动（元）</th><th>变动后余额（元）</th><th>备注 / 成交明细</th></tr></thead><tbody>${entries.map(record).join("")}</tbody></table></div>`}
    <div class="strip">净转入 = 累计转入 − 累计转出。首次校准设置现金起点，之后校准记差额。买卖金额已计入费用。</div></section>`;
}
function fundModal(kind) {
  const f = state.funds;
  const calibrate = kind === "calibrate";
  const caption = calibrate
    ? "请先补录并确认已有持仓和成交，再填券商当前可用现金。不要包含持仓市值。"
    : f.cash == null
      ? "首笔转入将从零开始记账。已有持仓请先补录，再用资金校准设置现金。此操作不会实际转账。"
      : `仅记录已完成的${flows[kind]}，不会操作银行或券商账户。`;
  modal.version = f.version;
  modal.token = crypto.randomUUID();
  show(
    flows[kind],
    `<p class="note">${caption}</p>
  ${input("amount", calibrate ? "实际可用现金（元）" : flows[kind].slice(2) + "金额（元）", "", calibrate ? "填写余额，可为 0" : "输入正数，最多两位小数")}
  <label>备注（选填）<input name="note" type="text" maxlength="80" autocomplete="off" placeholder="最多 80 个字"></label>
  <div class="estimate" id="cash-preview" aria-live="polite"></div>`,
    calibrate ? "确认校准" : "确认记录" + flows[kind].slice(2),
  );
  const field = $("form").elements.amount;
  function preview() {
    const valid = /^[0-9]{1,11}(?:\.[0-9]{1,2})?$/.test(field.value);
    const amount = valid ? Math.round(Number(field.value) * 100) * 100 : null;
    const after = !valid
      ? null
      : calibrate
        ? amount
        : (f.cash ?? 0) + (kind === "deposit" ? amount : -amount);
    const delta = after == null || f.cash == null ? null : after - f.cash;
    const line = (k, v) => `<div class="line"><span>${k}</span><b>${v}</b></div>`;
    $("cash-preview").innerHTML =
      line("当前可用现金", f.cash === null ? "未校准" : cashValue(f.cash)) +
      (calibrate && f.cash != null ? line("校准差额", cashValue(delta, true)) : "") +
      line("记账后可用现金", after != null && after < 0 ? "余额不足" : cashValue(after)) +
      line("预计总资产", after == null || after < 0 ? "—" : money(after + state.value));
  }
  field.oninput = preview;
  preview();
  field.focus();
}
function heading(title, n, link = "", gold = false) {
  return `<div class="section-title"><div class="label"><h2>${title}</h2><span class="count ${gold && n ? "gold" : ""}">${n}</span></div>${link}</div>`;
}
function watchTable(home) {
  return `<section class="card watch">${heading(home ? "本周入选" : "入选标的", state.watch.length, home ? '<a class="link" href="#watch">查看全部</a>' : '<span class="note">沪深 300</span>')}
  <div class="scroll"><table><thead><tr><th>标的</th><th class="chartcol">近 20 日</th><th>最新价</th><th>涨跌幅</th><th class="optional">55 日前高</th>${home ? "" : "<th class='optional'>行情时间</th>"}<th>收盘信号</th></tr></thead>
  <tbody>${state.watch
    .map((w) => {
      const s = w.symbol,
        q = state.market[s],
        v = (q.price / q.prev - 1) * 100;
      return `<tr class="rowlink" data-do="detail" data-key="${s}"><td>${stock(s, w.rank)}</td><td class="chartcol">${spark(w)}</td><td>${price(q.price)}</td><td class="${color(v)}">${q.halted ? "—" : pct(v)}</td><td class="optional">${fmt(w.high)}</td>${home ? "" : `<td class="optional">${esc(q.at)}</td>`}<td><span class="pill ${w.breakout ? "active" : ""}">${w.breakout ? "已突破" : q.halted ? "停牌" : "观察中"}</span></td></tr>`;
    })
    .join("")}</tbody></table></div>
  <div class="strip">以收盘价确认突破，盘中涨跌仅供查看。点击标的可查看详情。</div></section>`;
}
function alertPanel() {
  const a = state.alerts;
  if (!a) return "";
  const tag = a.enabled ? "已开启" : a.configured ? "未开启" : "未配置";
  const hint = a.configured
    ? `${hidden ? "••••" : esc(a.recipient)} · ${a.enabled ? "每条新策略信号提醒一次" : "开启后接收实盘建议股数"}`
    : "当前没有可用的发信配置";
  return `<section class="card item alert-panel"><div><span class="label"><strong>交易邮件提醒</strong><span class="pill ${a.enabled ? "active" : ""}">${tag}</span></span><small>${hint}</small></div>
    ${a.configured ? btn("alerts", "", a.enabled ? "管理提醒" : "开启提醒", a.enabled ? "outline" : "primary") : ""}</section>`;
}
function alertDialog() {
  const a = state.alerts;
  modal.enable = !a.enabled;
  show(
    "交易邮件提醒",
    `<div class="summary"><div>收件邮箱</div><strong>${esc(a.recipient)}</strong></div>
    <p class="note">策略同步后，工作台会在预计交易日 09:30 前，对每条新信号发送一次邮件。内容包括标的、方向、限价、建议股数和参考金额，不附账户余额或持仓清单。</p>
    <p class="note sync-note">股数按实盘账本及收盘行情估算。现金或持仓变化后，页面会重新计算，已发邮件不重复发送。手动记录不发邮件。</p>
    <p class="note sync-note">${a.enabled ? "关闭后仍可在此查看交易记录。" : "请确认收件邮箱。开启后也会处理还在提醒时间内、尚未发送的待确认信号。"}</p>`,
    a.enabled ? "关闭提醒" : "确认开启",
  );
}
function mailLabel(t) {
  if (t.source === "manual") return "";
  const queued = t.status !== "pending" ? "未发送" : state.alerts?.enabled ? "等待发信" : "提醒未开启";
  return (
    {
      queued,
      sent: "邮件已发",
      sending: "发信中",
      expired: "已过提醒时间",
      failed: "发信失败",
      unknown: "请核对收件箱",
      legacy: "历史记录",
    }[t.mail_state] || ""
  );
}
function recommendation(t) {
  if (t.source === "manual") return "参考";
  return t.mail_state === "legacy" && t.status !== "pending" ? "历史参考" : "实盘建议";
}
function planDetails(t) {
  if (t.source === "manual") return "";
  const changed =
    t.mail_state === "sent" && (t.mail_qty !== t.planned_qty || t.mail_price !== t.planned_price);
  const status = t.mailed_at
    ? `${mailLabel(t)} · ${esc(t.mailed_at.slice(0, 19).replace("T", " "))}`
    : mailLabel(t);
  return `<div class="advice"><strong>${esc(t.explanation || "")}</strong>
    ${t.reserved ? `<span>预计占用 ${money(t.reserved)} 元，含费用和滑点</span>` : ""}
    <span>${status}</span>
    ${changed ? `<span class="forecast">邮件发送时为 ${price(t.mail_price)} 元 × ${qty(t.mail_qty)} 股，账本或策略数据更新后已重算。</span>` : ""}
  </div>`;
}
function pendingPanel() {
  const list = pending();
  return `<section class="card ${list.length ? "pending" : ""}">${heading("待确认交易", list.length, '<a href="#trades" class="link">全部记录</a>', true)}
    ${
      !list.length
        ? empty("orders", "暂无待确认交易", "触发买卖信号后，记录会显示在这里")
        : list
            .slice(0, 4)
            .map(
              (t) =>
                `<div class="item"><div>${direction(t)} ${label(t.symbol)}<small>${code(t.symbol)} · ${t.day}</small><span class="sub">${recommendation(t)} ${price(t.planned_price)} 元 × ${qty(t.planned_qty)} 股</span>${t.source !== "manual" ? `<small>${esc(t.explanation || "")} · ${mailLabel(t)}</small>` : ""}</div>${btn("resolve", t.id, "去确认", "primary")}</div>`,
            )
            .join("")
    }
    ${list.length ? '<div class="strip">待确认交易不影响现金、持仓市值与盈亏。</div>' : ""}</section>`;
}
const emptyHoldings = () =>
  empty("positions", "当前暂无持仓", "确认买入后，持仓将自动更新", btn("new", "", "记录已有持仓"));
function estimate(p) {
  return p.pending
    ? `<small class="forecast">${p.projected < 0 ? "预计卖出超过持仓" : `预计 ${qty(p.projected)} 股`} · 待确认</small>`
    : "";
}
function heldPanel() {
  return `<section class="card">${heading("当前持仓", state.positions.filter((p) => p.qty).length, '<a href="#positions" class="link">持仓明细</a>')}
    ${state.positions.length ? state.positions.map((p) => `<div class="item">${stock(p.symbol)}<div class="end">${qty(p.qty)} 股${estimate(p)}${p.qty ? `<small class="${color(p.gain)}">${money(p.gain, true)} 元</small>` : ""}</div></div>`).join("") : emptyHoldings()}</section>`;
}
function positionsTable() {
  return `<section class="card">${heading("持仓明细", state.positions.filter((p) => p.qty).length)}
    ${
      !state.positions.length
        ? emptyHoldings()
        : `<div class="scroll"><table><thead><tr><th>标的</th><th>持仓股数</th><th>持仓成本价</th><th>最新价</th><th>持仓市值</th><th>持仓盈亏</th><th>收益率</th><th>操作</th></tr></thead>
    <tbody>${state.positions.map((p) => `<tr><td>${stock(p.symbol)}</td><td>${qty(p.qty)}${estimate(p)}</td><td>${p.qty && !hidden ? price(p.cost / p.qty) : "—"}</td><td>${price(state.market[p.symbol].price)}<small>${esc(state.market[p.symbol].at)}</small></td><td>${money(p.value)}</td><td class="${color(p.gain)}">${money(p.gain, true)}</td><td class="${color(p.gain)}">${p.cost && !hidden ? pct((p.gain / p.cost) * 100) : "—"}</td><td>${p.qty ? btn("sell", p.symbol, "记录卖出") : '<a class="link" href="#trades">查看记录</a>'}</td></tr>`).join("")}</tbody></table></div>`
    }
    <div class="strip">持仓按确认顺序计算，成本含买入费用。待确认数量为参考值，不计入实际盈亏。</div></section>`;
}
function tradesTable() {
  let trades = state.trades.filter((t) => filter === "all" || filter === t.status);
  return `${alertPanel()}<section class="card">${heading("交易流水", state.trades.length)}
  <div class="tabs">${Object.entries({ all: "全部", ...states })
    .map(([k, v]) =>
      btn("filter", k, v + (k === "pending" ? ` ${pending().length}` : ""), filter === k ? "active" : ""),
    )
    .join("")}</div>
  ${
    !trades.length
      ? empty("orders", "暂无相关记录", "策略信号和手动记录都会保存在交易流水中")
      : `
  <div class="scroll"><table><thead><tr><th>标的</th><th>方向</th><th>状态</th><th>操作</th><th>交易日</th><th>参考价 / 建议股数</th><th>成交价 / 股数</th><th>费用</th><th>已实现盈亏</th><th>来源</th></tr></thead>
  <tbody>${trades.map((t) => `<tr><td>${stock(t.symbol)}</td><td>${direction(t)}</td><td>${badge(t.status)}</td><td>${t.status === "pending" ? btn("resolve", t.id, "去确认") : btn("record", t.id, "详情")}</td><td>${t.day}</td><td>${price(t.planned_price)} / ${qty(t.planned_qty)}${t.source === "manual" ? "" : `<small>${recommendation(t)} · ${mailLabel(t)}</small>`}</td><td>${t.qty ? `${price(t.price)} / ${qty(t.qty)}` : "—"}</td><td>${t.fee != null ? money(t.fee) : "—"}</td><td class="${color(t.gain)}">${t.gain != null ? money(t.gain, true) : "—"}</td><td>${esc(t.reason)}<small>${t.source === "manual" ? "手动" : `策略 ${esc(t.source)}`}</small></td></tr>`).join("")}</tbody></table></div>`
  }
  <div class="strip">实盘建议按已确认资产和收盘行情计算。买入按代码顺序预留资金，不计入待确认卖出回款。请按实际成交确认。</div></section>`;
}
function updateWarning() {
  $("warning").textContent =
    state.error ||
    (state.closing ? "正在校验行情并生成收盘记录，完成后会自动更新…" : "") ||
    state.issue ||
    (state.day < state.today ? `策略记录截至 ${state.day}。新一期收盘完成后可通过「同步策略」接入。` : "");
}
function render() {
  if (!state) return;
  if (state.funds) pages.funds = "资金管理";
  page = Object.hasOwn(pages, location.hash.slice(1)) ? location.hash.slice(1) : "home";
  const n = pending().length;
  $("nav").innerHTML = Object.entries(pages)
    .map(
      ([k, v]) =>
        `<a href="#${k}" ${page === k ? 'class="active" aria-current="page"' : ""}>${v}${n && k === "trades" ? `<span class="count gold">${n}</span>` : ""}</a>`,
    )
    .join("");
  $("title").textContent = pages[page];
  $("caption").textContent = `沪深 300 · 周选八只　|　策略收盘 ${state.day}`;
  $("privacy").innerHTML = icon(hidden ? "hide" : "eye", 20);
  $("privacy").title = hidden ? "显示金额" : "隐藏金额";
  $("privacy").setAttribute("aria-label", $("privacy").title);
  $("refresh").disabled = state.offline || state.refreshing;
  $("refresh").innerHTML =
    icon("refresh") + (state.offline ? "离线行情" : state.refreshing ? "更新中…" : "刷新行情");
  updateWarning();
  $("workspace").className = page;
  $("workspace").innerHTML =
    page === "home"
      ? `${metrics()}<div class="grid">${watchTable(true)}<div class="stack">${pendingPanel()}${heldPanel()}</div></div>`
      : page === "watch"
        ? watchTable(false)
        : page === "positions"
          ? metrics() + positionsTable()
          : page === "funds"
            ? fundsPanel()
            : tradesTable();
  document.querySelectorAll(".positions tbody tr, .trades tbody tr, .funds tbody tr").forEach((row) => {
    const headers = row.closest("table").tHead.rows[0].cells;
    Array.from(row.cells).forEach((cell, i) => {
      cell.dataset.label = headers[i].textContent;
    });
  });
  const times = new Set([...state.watch, ...state.positions].map((x) => state.market[x.symbol].at));
  $("footer").innerHTML =
    `<span>行情 ${times.size === 1 ? esc([...times][0]) : "分标的更新，详情见各股"}　·　人民币计价　·　仅记账，不向券商下单</span><button data-do="sync">策略 ${state.strategy} · ${state.number}　同步策略</button>`;
}
function show(title, body, submit = "") {
  $("form").innerHTML =
    `<div class="section-title"><h2 id="modal-title">${title}</h2>${btn("dismiss", "", icon("close", 20), "icon")}</div>${body}<div class="error" role="alert"></div>
  ${submit ? `<div class="actions">${modal.mode === "resolve" ? btn("skip", modal.key, "标记未成交", "skip") : ""}${btn("dismiss", "", "取消", "outline")}<button type="submit" class="primary">${submit}</button></div>` : ""}`;
  $("form").querySelector(".icon").setAttribute("aria-label", "关闭");
  if (!$("dialog").open) $("dialog").showModal();
}
function input(key, text, value = "", placeholder = "请输入", extra = "") {
  return `<label>${text}<input name="${key}" inputmode="${key === "qty" || key === "number" ? "numeric" : "decimal"}" placeholder="${placeholder}" autocomplete="off" value="${esc(value)}" required ${extra}></label>`;
}
function details(s) {
  const w = state.watch.find((x) => x.symbol === s),
    q = state.market[s],
    p = state.positions.find((x) => x.symbol === s);
  show(
    "标的详情",
    `<div class="summary"><div class="line">${stock(s)}<b>${price(q.price)} 元</b></div>
    ${
      w
        ? `${spark(w)}<div class="line"><span class="note">近 20 日收盘走势</span><span class="note">前高 ${fmt(w.high, 2, 4)} 元</span></div>
    <div class="line"><span>收盘信号</span><strong>${w.breakout ? "已突破" : "观察中"}</strong></div>`
        : ""
    }
    <div class="line"><span>实际持仓</span><strong>${qty(p?.qty || 0)} 股</strong></div>
    ${p ? estimate(p) : ""}<div class="line"><span class="note">报价时间</span><span class="note">${esc(q.at)}</span></div></div>
    <div class="actions">${p?.qty ? btn("sell", s, "记录卖出", "outline") : ""}${btn("new", s, "记录买入", "primary")}</div>`,
  );
}
function manual(key, side) {
  const s = key || state.watch[0]?.symbol || Object.keys(state.market)[0];
  const symbols = [
    ...new Set([
      s,
      ...state.watch.map((x) => x.symbol),
      ...state.positions.map((x) => x.symbol),
      ...Object.keys(state.market).sort(),
    ]),
  ];
  modal.token = crypto.randomUUID();
  show(
    "记录交易",
    `<p class="note">保存后进入待确认列表，核实成交后计入持仓。</p>
  <label>标的<select name="symbol">${symbols.map((x) => `<option value="${x}">${code(x)}　${label(x)}</option>`).join("")}</select></label>
  <label>方向<select name="side"><option value="BUY">买入</option><option value="SELL" ${side === "SELL" ? "selected" : ""}>卖出</option></select></label>
  <div class="line">${input("price", "参考价（元）", state.market[s].price / 10000)}${input("qty", "参考数量（股）", "", "正整数")}</div>
  <div class="estimate" id="estimate"></div>`,
    "加入待确认",
  );
  const form = $("form").elements;
  function fill() {
    const q = state.market[form.symbol.value],
      p = state.positions.find((x) => x.symbol === form.symbol.value);
    form.price.value = q.price / 10000;
    form.qty.value = form.side.value === "SELL" && p?.qty ? p.qty : "";
    $("estimate").textContent = `已确认持仓 ${qty(p?.qty || 0)} 股　·　报价 ${esc(q.at)}`;
  }
  fill();
  form.symbol.onchange = form.side.onchange = fill;
}
function tradeModal(key, mode) {
  const t = state.trades.find((t) => t.id === Number(key));
  if (!t) return;
  const held = state.positions.find((x) => x.symbol === t.symbol)?.qty || 0;
  modal.version = state.funds?.version;
  const cash = state.funds?.cash;
  modal.signal = t.signal;
  modal.source = t.source;
  const summary = `<div class="summary"><div class="line"><strong>${direction(t)} ${label(t.symbol)} · ${code(t.symbol)}</strong>${badge(t.status)}</div>
  <div class="line"><span class="note">${t.day} · ${esc(t.reason)}</span><span>${recommendation(t)} ${price(t.planned_price)} × ${qty(t.planned_qty)} 股</span></div>${planDetails(t)}</div>`;
  if (mode === "record")
    return show(
      "交易详情",
      `${summary}${t.qty ? `<p>实际成交 ${price(t.price)} 元 × ${qty(t.qty)} 股</p><p>费用 ${money(t.fee)} 元</p>` : ""}<p class="note">处理时间 ${esc(t.resolved?.slice(0, 19).replace("T", " "))}</p>`,
    );
  if (mode === "skip")
    return show(
      "标记未成交",
      `${summary}<p>这笔记录将保留在流水中，实际持仓和盈亏保持不变。</p>`,
      "确定未成交",
    );
  if (t.day > state.today)
    return show(
      "待确认交易",
      `${summary}<p class="note">预单尚未到预计交易日。请等实际成交后再确认。</p><div class="actions">${btn("skip", key, "标记未成交", "outline")}</div>`,
    );
  show(
    "确认实际成交",
    `${summary}<p class="note">按实际成交均价和总股数填写。部分成交只计入下方数量，剩余部分不再挂起。</p>
    <div class="line">${input("price", "成交均价（元）", t.source === "manual" ? t.planned_price / 10000 : "", "实际均价")}${input("qty", "成交数量（股）", t.source === "manual" ? t.planned_qty : "", "实际股数")}</div>
    ${input("fee", "交易费用合计（元）", "0")}
    <div id="estimate" class="estimate"></div>`,
    "确认入账",
  );
  const form = $("form").elements;
  function calc() {
    const n = Number(form.qty.value),
      v = Number(form.price.value) * n,
      after = held + (t.side === "BUY" ? n : -n);
    const next = cash + Math.round((v * (t.side === "BUY" ? -1 : 1) - Number(form.fee.value)) * 10000);
    $("estimate").textContent =
      `成交额 ${Number.isFinite(v) ? money(Math.round(v * 10000)) : "—"} 元　·　${after < 0 ? "超过已确认持仓" : `确认后持仓 ${Number.isInteger(after) ? qty(after) : "—"} 股`}`;
    if (cash != null && Number.isFinite(next))
      $("estimate").textContent += next < 0 ? "　·　可用现金不足" : `　·　确认后现金 ${cashValue(next)} 元`;
  }
  form.price.oninput = form.qty.oninput = form.fee.oninput = calc;
  calc();
}
function toast(msg) {
  clearTimeout(toastTimer);
  $("toast").textContent = msg;
  $("toast").hidden = false;
  toastTimer = setTimeout(() => {
    $("toast").hidden = true;
  }, 3200);
}
async function load(path = "state", body) {
  const current = ++revision;
  const r = await fetch(
    "/api/" + path,
    body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Ledger": "local" },
          body: JSON.stringify(body),
        }
      : {},
  );
  if (r.status === 401 && location.protocol === "https:") {
    location.replace("/login");
    throw Error("请重新登录");
  }
  const data = await r.json();
  if (!r.ok) throw Error(data.error || "操作失败");
  if (current !== revision) return;
  const changed = JSON.stringify(state) !== JSON.stringify(data);
  state = data;
  $("status").textContent = "本地账本";
  $("status").classList.remove("down");
  if (changed) render();
  else updateWarning();
}
async function poll() {
  if (busy) return;
  try {
    await load();
  } catch {
    $("status").textContent = "连接中断";
    $("status").classList.add("down");
    $("warning").textContent = "本地服务连接中断，当前数据可能已过期。正在重试…";
  }
}
$("form").onsubmit = async (e) => {
  e.preventDefault();
  if (busy) return;
  const data = Object.fromEntries(new FormData(e.target));
  const { key, mode, token } = modal;
  busy = true;
  const submit = e.target.querySelector('[type="submit"]');
  if (submit) submit.disabled = true;
  try {
    if (["fund", "resolve"].includes(mode) && modal.version !== state.funds?.version) {
      throw Error("现金或成交已更新，请关闭弹窗后重新核对");
    }
    if (mode === "fund") {
      flowFilter = "all";
      await load("funds", { ...data, kind: key, key: token, version: modal.version });
    } else if (mode === "alerts") await load("alerts", { enabled: modal.enable });
    else if (mode === "sync") await load("import", data);
    else if (mode === "close") await load("close", { number: modal.number });
    else if (mode === "new" || mode === "sell") await load("manual", { ...data, key: token });
    else
      await load("resolve", {
        ...data,
        id: key,
        signal: modal.signal,
        version: modal.version,
        source: modal.source,
        action: mode === "skip" ? "skip" : "confirm",
      });
    $("dialog").close();
    if (["new", "sell"].includes(mode)) {
      filter = "pending";
      location.hash = "trades";
      render();
    }
    toast(
      {
        alerts: "交易邮件提醒已更新",
        fund: "资金已记账，可在资金流水中查看",
        close: "已启动收盘，完成后自动更新",
        resolve: "已确认成交，资金、持仓与盈亏已更新",
        skip: "已标记为未成交",
        sync: "策略已同步",
      }[mode] || "已添加待确认交易",
    );
  } catch (err) {
    e.target.querySelector(".error").textContent = err.message;
  } finally {
    busy = false;
    if (submit) submit.disabled = false;
  }
};
$("dialog").addEventListener("cancel", (e) => {
  if (busy) e.preventDefault();
});
document.addEventListener("click", async (e) => {
  const el = e.target.closest("[data-do]");
  if (!el || busy) return;
  const mode = el.dataset.do,
    key = el.dataset.key;
  if (mode === "dismiss") return $("dialog").close();
  if (!state) return;
  if (mode === "flowFilter") {
    flowFilter = key;
    render();
    return;
  }
  if (mode === "filter") {
    filter = key;
    render();
    return;
  }
  if (mode === "refresh") {
    busy = true;
    try {
      await load("refresh", {});
      toast("正在获取最新报价");
    } catch (err) {
      toast(err.message);
    } finally {
      busy = false;
    }
    return;
  }
  modal = { mode, key };
  if (mode === "alerts") alertDialog();
  else if (mode === "fund") fundModal(key);
  else if (mode === "detail") details(key);
  else if (mode === "close") {
    modal.number = state.number;
    show(
      "运行当日收盘",
      `<p class="note">将从 ${state.number} 号模拟盘续记 ${state.today}，下载当日行情并核验两套模拟账本。只有主账户的交易信号会进入待确认列表。请确认今天为下一个交易日，且尚未单独运行模拟盘。</p>`,
      "运行收盘",
    );
  } else if (mode === "sync")
    show(
      "同步策略",
      `<div class="summary"><strong>沪深 300 · 周选八只</strong><p class="note">${state.strategy} · guard02</p><div class="line"><span>已同步至 ${state.day}</span><b>编号 ${state.number}</b></div></div>
  ${state.closing ? '<p class="note">收盘运行中，完成后自动更新。</p>' : state.canClose ? btn("close", "", "运行当日收盘", "primary") : '<p class="note">下一交易日 16 点后可运行收盘。</p>'}
  <p class="note sync-note">如果已经单独运行模拟盘，请填入紧接上期的成功收盘编号。</p>
  ${input("number", "下一期模拟盘编号", "", "输入已生成的编号")}`,
      "核验并同步",
    );
  else if (mode === "new" || mode === "sell") manual(key, mode === "sell" ? "SELL" : "BUY");
  else tradeModal(key, mode);
});
$("privacy").onclick = () => {
  hidden = !hidden;
  localStorage.setItem("mask", hidden ? "1" : "0");
  render();
};
$("new").innerHTML = icon("plus") + "记录交易";
$("sync").innerHTML = icon("sync", 19) + "<span>同步策略</span>";
if (location.protocol === "https:") {
  const logout = document.createElement("button");
  logout.textContent = "退出";
  logout.className = "link";
  logout.setAttribute("aria-label", "退出登录");
  logout.onclick = async () => {
    try {
      const response = await fetch("/logout", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Ledger": "local" },
        body: "{}",
      });
      if (response.status !== 204) throw Error();
      location.replace("/login");
    } catch {
      toast("退出失败，请检查网络并重试");
    }
  };
  document.querySelector(".tools").append(logout);
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) location.reload();
  });
}
window.onhashchange = () => {
  if (page === "trades") filter = "all";
  if (page === "funds") flowFilter = "all";
  $("dialog").close();
  render();
  window.scrollTo(0, 0);
};
poll();
setInterval(poll, 5000);
