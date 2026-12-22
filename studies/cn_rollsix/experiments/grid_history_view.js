 const years=selected.annual
 const yearly=Object.keys(years).map(y=>{
  const a=years[y], b=baseline.annual[y], delta=a-b
  return '<tr><td>'+y+'</td><td>'+pct(a)+'</td><td>'+pct(b)+'</td><td class="'+cls(delta)+'">'+(delta>0?'+':'')+(delta*100).toFixed(2)+'</td></tr>'
 }).join('')
 el('annual').innerHTML='<h2>'+t.name+' · 持续持有期间的逐年收益</h2><p class="muted">保留上年末持仓和现金，按所选区间和执行方式计算。2010 年只计 7 月 16 日起的交易。</p><div class="scroll"><table style="width:100%;min-width:500px"><thead><tr><th>年份</th><th>所选方法</th><th>直接复投</th><th>领先幅度（百分点）</th></tr></thead><tbody>'+yearly+'</tbody></table></div>'
