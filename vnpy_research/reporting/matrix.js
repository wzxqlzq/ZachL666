(() => {
  const el = id => document.getElementById(id);
  const {markets, rows, selectors, strategies, accounts, benchmarks} = JSON.parse(el("data").textContent);
  if (!rows.length) return;
  el("dashboard").hidden = false;
  const metric = el("metric"), market = el("market"), selector = el("selector"),
        strategy = el("strategy"), pair = el("pair");
  const names = {fixed:"全池",momentum:"动量",low_volatility:"低波动",near_high:"接近高点",trend:"趋势",turtle:"海龟",dual_ma:"双均线"};
  function profile(spec) {
    switch (spec.name) {
      case "fixed": return "当期股票池全部标的";
      case "momentum": return spec.lookback+" 日动量前 "+spec.top_n+" 名";
      case "low_volatility": return spec.lookback+" 日收益波动最小的 "+spec.top_n+" 只";
      case "near_high": return "收盘价最接近 "+spec.lookback+" 日最高价的 "+spec.top_n+" 只";
      case "trend": return "收盘价 > MA"+spec.fast+" > MA"+spec.slow+(spec.top_n?"，按快慢均线比取前 "+spec.top_n+" 名":"");
      case "turtle": return spec.entry_window+" 日突破 / "+spec.exit_window+" 日退出";
      case "dual_ma": return "双均线 "+spec.fast+" / "+spec.slow+" 日";
    }
  }
  const label = r => names[selectors[r.selector].name]+" "+r.selector+" × "+names[strategies[r.strategy].name]+" "+r.strategy;
  const fmt = n => n == null ? "—" : n.toLocaleString("zh-CN", {minimumFractionDigits:2, maximumFractionDigits:2});
  const value = (r,k) => k === "fills" ? r[k] : fmt(r[k]);
  const byCode = new Map(rows.map(r => [r.market + ":" + r.combination, r]));
  const pairs = rows.filter(r => r.market === rows[0].market);
  const button = (title,fn) => {
    const b=document.createElement("button");
    b.textContent=title;
    b.onclick=fn;
    return b;
  };
  function table(head, records) {
    const t=document.createElement("table");
    const header=t.createTHead().insertRow();
    for (const title of head) {
      const th=document.createElement("th");
      th.textContent=title;
      header.append(th);
    }
    const body=t.createTBody();
    for (const cells of records) {
      const row=body.insertRow();
      for (const cell of cells) row.insertCell().append(cell);
    }
    return t;
  }
  function show(r) {
    market.value=r.market;
    selector.value="";
    strategy.value="";
    refresh(r.combination);
    el("compare").scrollIntoView({behavior:"smooth"});
  }
  function annualReturns(filtered) {
    const years = [...new Set(Object.keys(filtered[0].daily).map(d=>d.slice(0,4)))];
    const rows = filtered.map(r=>{
      const ends = {};
      for(const [day,nav] of Object.entries(r.daily)) ends[day.slice(0,4)]=nav;
      return [label(r), ...years.map((year,i)=>{
        const opening = i ? ends[years[i-1]] : 1;
        const gain = opening > 0 ? 100*(ends[year]/opening-1) : null;
        const cell = document.createElement("span");
        cell.textContent = fmt(gain);
        if(gain) cell.className = gain>0 ? "pos" : "neg";
        return cell;
      })];
    });
    return table(["选股 × 交易",...years],rows);
  }
  const annual = document.createElement("div");
  annual.className = "scroll";
  const title = document.createElement("h3");
  title.textContent = "分年度收益 (%)";
  const note = document.createElement("p");
  note.textContent = "按上年末净值连续计算，不重置仓位。首尾年份仅包含回测区间内的交易日。";
  el("compare").append(title,note,annual);
  function heat() {
    const k=metric.value;
    const peak=rows.reduce((v,r)=>Math.max(v,Math.abs(r[k]||0)),0)||1;
    el("heat").replaceChildren(table(["选股 × 交易",...Object.values(markets)],
      pairs.map(p=>[label(p),...Object.keys(markets).map(code=>{
        const r=byCode.get(code+":"+p.combination);
        const b=button(value(r,k),()=>show(r));
        const color=r[k]<0?"184,67,42":"0,133,115";
        b.style.background=r[k] == null ? "#f3f5f6" : "rgba("+color+","+(0.04+0.27*Math.abs(r[k])/peak)+")";
        b.title=markets[code]+" · "+label(r)+" · "+r.fills+" 次成交";
        return b;
      })])));
  }
  function details() {
    const r=byCode.get(market.value+":"+pair.value);
    const root=el("facts");
    const p=document.createElement("p");
    p.className="hint";
    const sel=selectors[r.selector], strat=strategies[r.strategy], exec=accounts[r.market].execution;
    p.textContent=markets[r.market]+" · "+r.currency+" ｜ "+(sel.frequency==="weekly"?"每周":"每日")+"选股："+profile(sel)
      +" ｜ 交易："+profile(strat)+" ｜ ATR"+strat.atr_window+" × "+strat.stop_atr_multiple
      +" · 单笔风险 "+fmt(strat.risk_per_trade*100)+"% ｜ 单边费率 "+exec.commission_bps+" bp · 滑点 "+exec.slippage_bps+" bp";
    root.replaceChildren(p,table(["初始资金","期末权益","已实现盈亏","持仓盈亏","佣金","分红","拒单","平均仓位 (%)"],
      [[fmt(r.initial_cash),fmt(r.final_equity),fmt(r.realized_pnl),fmt(r.open_pnl),fmt(r.commission),fmt(r.dividends),r.rejected,fmt(r.average_usage_pct)]]));
    const links=document.createElement("div");
    links.className="links";
    const dir=r.market+"/"+r.combination+"/";
    const files={"选股快照":r.market+"/selections_"+r.selector+".csv","信号":dir+"signals.csv","委托":dir+"orders.csv","交易":dir+"trades.csv","权益":dir+"equity_curve.csv"};
    if (r.ledger) files["公司行为入账"]=dir+"entitlements.csv";
    for (const [name,href] of Object.entries(files)) {
      const a=document.createElement("a");
      a.textContent=name+" ↓";
      a.href=href;
      a.download="";
      links.append(a);
    }
    root.append(links);
    const tradeBox=document.createElement("div");
    tradeBox.className="scroll";
    if (r.trades.length) tradeBox.append(table(["标的","状态","股数","入场时间","买价","离场时间","卖价/末价","净盈亏","收益 (%)"],
      r.trades.map(t=>[t.symbol,t.exit_time?"已平仓":"持仓",t.shares,t.entry_time.slice(0,16),fmt(t.entry_price),
        t.exit_time?t.exit_time.slice(0,16):"—",fmt(t.last_price),fmt(t.net_pnl),fmt(t.return_pct)])));
    else tradeBox.textContent="本期无成交";
    root.append(tradeBox);
  }
  function refresh(preferred) {
    const filtered=rows.filter(r=>r.market===market.value && (!selector.value||r.selector===selector.value)
      && (!strategy.value||r.strategy===strategy.value));
    const k=metric.value;
    filtered.sort((a,b)=>(b[k]??-Infinity)-(a[k]??-Infinity));
    const lines=filtered.map(r=>({name:label(r),x:Object.keys(r.daily),y:Object.values(r.daily),mode:"lines",line:{width:2}}));
    const pool=accounts[market.value], n=Object.keys(pool.membership||{}).length;
    el("pool").textContent=pool.symbols.length+" 只标的 · "+(n?n+" 期按日期生效的成分表":"固定样本回溯，存在幸存者偏差");
    const base=benchmarks[market.value];
    if (base) {
      const idx={CSI300:"沪深300",HSI:"恒生指数",SP500:"标普500",NDX:"纳斯达克100"}[base[0].index];
      for (const [name,key,color] of [[idx,"index_nav","#555a66"],["期初等权","equal_weight_nav","#956930"]]){
        lines.push({name,x:base.map(b=>b.date),y:base.map(b=>b[key]),mode:"lines",line:{width:2,dash:"dot",color}});
      }
      const link=document.createElement("a");
      link.href=market.value+"/benchmarks.csv";
      link.textContent="　"+idx+" "+fmt(100*(base.at(-1).index_nav-1))+"% · 等权 "+fmt(100*(base.at(-1).equal_weight_nav-1))+"% ↓";
      el("pool").append(link);
    }
    Plotly.react("curve",lines,{height:345,margin:{t:18,l:55,r:14,b:50},hovermode:"x unified",
      font:{color:"#536b78"},legend:{orientation:"h",y:-0.18},yaxis:{title:{text:"净值"},gridcolor:"#e6edef"},
      xaxis:{showgrid:false,type:"date"},colorway:["#007f73","#be721d","#495bc2","#c54d6e","#5089bb","#816044"]},
      {displaylogo:false,responsive:true,scrollZoom:false});
    annual.replaceChildren(...(filtered.length ? [annualReturns(filtered)] : []));
    el("ranking").replaceChildren(table(["选股 × 交易","收益 (%)",...(base?["对指数超额","对等权超额"]:[]),"选股差","交易差","年化 (%)","回撤 (%)","夏普","平均仓位 (%)","胜率 (%)","盈亏比","成交","拒单","未平仓"],
      filtered.map(r=>[button(label(r),()=>{pair.value=r.combination;details();el("detail").scrollIntoView({behavior:"smooth"});}),
        fmt(r.return_pct),...(base?[fmt(r.excess_index_pct),fmt(r.excess_equal_weight_pct)]:[]),fmt(r.selector_delta_return_pct),fmt(r.strategy_delta_return_pct),fmt(r.annualized_pct),
        fmt(r.max_drawdown_pct),fmt(r.sharpe),fmt(r.average_usage_pct),fmt(r.win_rate_pct),fmt(r.payoff_ratio),r.fills,r.rejected,r.open])));
    pair.replaceChildren(...filtered.map(r=>new Option(label(r),r.combination)));
    if (filtered.some(r=>r.combination===preferred)) pair.value=preferred;
    if (filtered.length) details();
    else el("facts").textContent="该配对未运行，请更换筛选条件。";
  }
  for(const [code,title] of Object.entries(markets)) market.add(new Option(title,code));
  for(const [select,key,title] of [[selector,"selector","全部选股"],[strategy,"strategy","全部交易"]]){
    select.add(new Option(title,""));
    const specs=key==="selector"?selectors:strategies;
    for(const id of new Set(pairs.map(p=>p[key]))) select.add(new Option(names[specs[id].name]+" "+id,id));
  }
  for(const select of [market,selector,strategy]) select.onchange=()=>refresh(pair.value);
  metric.onchange=()=>{heat();refresh(pair.value);};
  pair.onchange=details;
  heat();
  refresh();
})();
