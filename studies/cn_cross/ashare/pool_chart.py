"""An offline SVG comparison. All points are real accounts and all four panes are precomputed."""

from math import ceil, floor
from statistics import median
from xml.etree import ElementTree

PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>30A-26-VH · 随机股票池回放</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#eff4f3;color:#15334a;font:15px/1.6 -apple-system,BlinkMacSystemFont,"Microsoft YaHei",sans-serif}
main{max-width:1100px;margin:22px auto;padding:22px 30px 26px;border:1px solid #dae5e3;background:white;border-radius:15px}
span.k{color:#076959;font-size:13px;font-weight:650;letter-spacing:.04em}
h1{font-size:clamp(22px,3.4vw,33px);line-height:1.25;letter-spacing:.01em;margin:.45em 0 .28em}
p{margin:5px 0 12px;color:#486278}input{position:absolute;opacity:0;width:1px;height:1px}
label{display:inline-block;padding:7px 17px;margin:7px 3px 8px 0;cursor:pointer;border-radius:8px;background:#edf3f4;font-weight:550}
label[for=s]{margin-left:27px}
input:checked+label{background:#193a52;color:white}input:focus-visible+label{outline:3px solid #f4b06e}
article{display:none}#a:checked~#s:checked~.as,#a:checked~#r:checked~.ar,#g:checked~#s:checked~.gs,#g:checked~#r:checked~.gr{display:block}
svg{display:block;width:100%;height:auto;min-width:620px}svg text{font-family:inherit;font-size:14px;fill:#3f5e73;font-variant-numeric:tabular-nums}
.dot:hover,.dot:focus{stroke:#162d41;opacity:1;stroke-width:2;outline:none;cursor:help}
.box{overflow-x:auto}table{width:100%;min-width:610px;text-align:right;border-collapse:collapse;font-variant-numeric:tabular-nums}
td,th{padding:7px 13px;border-bottom:1px solid #deeaeb}td:first-child,th:first-child{text-align:left}
th{font-size:13px;background:#eef4f5;color:#476379}tr.active{background:#e8f4f2;font-weight:650}
footer{margin-top:16px;font-size:13px;color:#557083}
@media(max-width:720px){main{margin:0;padding:16px 12px}label{padding:6px 9px;font-size:13px}label[for=s]{margin-left:6px}}
</style></head><body><main><span class="k">沪深 300　 /　30A-26-VH　 /　2017.01.03 – 2026.12.16</span>
<h1>换一批股票，收益和回撤会如何变化？</h1>
<p>每个点代表一条完整回放。虚线左侧的账户最大回撤在 30% 以内，点越高，所选指标越高。悬停或聚焦可看路径明细。</p>
<input type="radio" name="trade" id="a" checked><label for="a">开盘竞价</label>
<input type="radio" name="trade" id="g"><label for="g">限价保护</label>
<input type="radio" name="metric" id="s" checked><label for="s">夏普</label>
<input type="radio" name="metric" id="r"><label for="r">复合年化</label>
@PANES@
<footer>两组各 100 条随机路径。每周均从当时的沪深 300 中选 10 只，匹配组逐周尽量保留与原池相同数量的旧股票。表中随机组展示各列中位数。同期路径共享市场历史，达标数不能直接推算未来概率。</footer>
</main></body></html>"""
GROUPS = [
    ("original", "原池 cap80", "#b7521d"),
    ("weekly", "每周随机", "#366bc6"),
    ("matched", "匹配留存率", "#008273"),
]


def pct(x):
    return f"{x:.2%}"


def chart(root, acct):
    panes = []
    maxdd = ceil(10 * max(float(r["mdd"]) for r in acct) + 0.25)
    for mech, tag in [("auction", "a"), ("guard02", "g")]:
        batch = {
            g: [r for r in acct if r["case"] == mech and r["group"] == g]
            for g, _, _ in GROUPS
        }
        assert [len(batch[g]) for g, _, _ in GROUPS] == [1, 100, 100]
        for key, c, name, step in [
            ("sharpe", "s", "夏普", 0.25),
            ("annual", "r", "复合年化", 0.05),
        ]:
            ys = [float(r[key]) for r in acct]
            lo = floor(min(min(ys), 0) / step - 0.15)
            hi = ceil(max(ys) / step + 0.5)

            def x(val):
                return 74 + 872 * val * 10 / maxdd

            def y(val, lo=lo, hi=hi, step=step):
                return 56 + 344 * (hi - val / step) / (hi - lo)

            def line(left, top, right, bottom):
                return f'<path stroke="#dfE7eb" d="M{left} {top} L{right} {bottom}"/>'

            svg = [
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 986 460" role="img" aria-label="风险收益分布">',
                f'<rect x="74" y="56" width="{x(0.3) - 74}" height="344" fill="#ecf7f3"/>',
            ]
            for t in range(lo, hi + 1):
                label = f"{t * step:.2f}" if c == "s" else f"{t * step:.0%}"
                yy = y(t * step)
                svg.append(
                    line(74, yy, 946, yy)
                    + f'<text x="60" y="{yy + 5}" text-anchor="end">{label}</text>'
                )
            for t in range(maxdd + 1):
                xx = x(t / 10)
                svg.append(
                    line(xx, 56, xx, 400)
                    + f'<text x="{xx}" y="425" text-anchor="middle">{t * 10}%</text>'
                )
            svg.append(
                f'<text x="74" y="35" font-weight="bold">{name}</text><text x="510" y="451" text-anchor="middle">最大回撤幅度</text><path stroke="#b34b26" stroke-width="2" stroke-dasharray="6 5" d="M{x(0.3)} 56 V400"/>'
            )
            body = []
            for j, (g, label, color) in enumerate(GROUPS):
                left = 486 + j * 155
                svg.append(
                    f'<circle cx="{left}" cy="30" r="6" fill="{color}"/><text x="{left + 14}" y="35">{label}</text>'
                )
                values = batch[g]
                ret, sr, dd, exposure = (
                    median(float(z[k]) for z in values)
                    for k in ("annual", "sharpe", "mdd", "mean_exposure")
                )
                passed = sum(int(z["eligible"]) for z in values)
                body.append(
                    f'<tr><td><b style="color:{color}">●　{label}</b></td><td>{pct(ret)}</td><td>{sr:.3f}</td><td>{pct(dd)}</td><td>{pct(exposure)}</td><td>{passed} / {len(values)}</td></tr>'
                )
            for g, label, color in GROUPS[1:] + GROUPS[:1]:
                for r in batch[g]:
                    xx, yy = x(float(r["mdd"])), y(float(r[key]))
                    assert 74 <= xx <= 946 and 56 <= yy <= 400
                    tip = f"{label} {int(r['trial']):03}　年化 {pct(float(r['annual']))}　夏普 {float(r['sharpe']):.3f}　回撤 {pct(float(r['mdd']))}　买入 {r['buys']} 次"
                    size, alpha = (9, 1) if g == "original" else (4.9, 0.67)
                    svg.append(
                        f'<circle class="dot" tabindex="0" cx="{xx:.3f}" cy="{yy:.3f}" r="{size}" opacity="{alpha}" fill="{color}" stroke="#fff" stroke-width="1"><title>{tip}</title></circle>'
                    )
            svg.append("</svg>")
            plot = "".join(svg)
            parsed = ElementTree.fromstring(plot)
            assert len(parsed.findall(".//{*}title")) == 201
            panes.append(
                f'<article class="{tag + c}"><div class="box">{plot}<table><thead><tr><th>候选名单</th><th>年化</th><th>夏普</th><th>最大回撤</th><th>日均仓位</th><th>回撤达标</th></tr></thead><tbody>{"".join(body)}</tbody></table></div></article>'
            )
    assert len(panes) == 4
    with (root / "pools.html").open("x", encoding="utf8") as f:
        f.write(PAGE.replace("@PANES@", "".join(panes)))
