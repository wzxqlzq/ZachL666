"""Supplementary inventory rules and out-of-sample-start diagnostics."""

from .grid_family import Family, Intent, aggressive, quote, lots
from .grid_book import GridEngine

EXTRA = {
    "channelpos": (
        "仓位阶梯",
        "箱体仓位阶梯",
        "前20日收盘区间映射七级仓位，价格越低股仓越高",
    ),
    "rsi": (
        "仓位阶梯",
        "RSI仓位阶梯",
        "前14日简单RSI按20到80映射七级仓位，强时减，弱时加",
    ),
    "infinite": ("再平衡", "无限网格", "每次成交上下1%重挂，维持初始本金90%的股票市值"),
    "daytrade": (
        "单向及双向",
        "双向日内做T",
        "首根中点双向阶梯，14点尝试恢复原仓，不足留到次日",
    ),
    "peak": (
        "顺势",
        "新高回撤阶梯",
        "已完成30分钟收盘高点逐步上移，回撤分批买，反弹卖旧股",
    ),
}


def rsi_map(prior, sessions):
    data = [round(100 * c) for _, c in prior if c]
    result = {}
    for day, s in sessions.items():
        prev = data[-15:]
        changes = [q - p for p, q in zip(prev, prev[1:], strict=False)]
        gross = sum(abs(x) for x in changes)
        result[day] = sum(max(0, x) for x in changes) / gross if gross else 0.5
        data.append(round(s.close * 100) + data[-1] - round(s.ref * 100))
    return result


def rung(fraction):
    return max(0, min(6, int(fraction * 6 + 0.5)))


class Inventory(Family):
    def __init__(self, k, capital, osc):
        super().__init__(k, capital)
        self.osc = osc
        self.level = None
        self.peak = 0
        self.refresh = k in {"daytrade", "peak"}

    def begin(self, q, div, day):
        super().begin(q, div, day)
        self.peak = max(self.peak - div * 100, q.mark)

    def edges(self, d):
        p = self.q.mid if self.k == "daytrade" else self.peak
        return [p * (1 - d * 0.01 * i) for i in range(4)]

    def proposals(self, index, mark, hi, low, pos, cash, fee):
        if self.k in {"channelpos", "rsi"}:
            if index:
                return []
            q = self.q
            x = (
                ((mark - q.lo) / (q.hi - q.lo) if q.hi != q.lo else 0.5)
                if self.k == "channelpos"
                else (self.osc[self.today] - 0.2) / 0.6
            )
            slot = rung(x)
            if slot == self.level:
                return []
            delta = (1 - slot / 30) * (pos * mark / 100 + cash) * 100 / mark - pos
            d = 1 if delta > 0 else -1
            return [
                Intent(d, aggressive(mark, d), lots(abs(delta)), "balance", slot=slot)
            ]
        if self.k == "infinite":
            sides = []
            for d in (1, -1):
                if d < 0 and pos <= 100:
                    continue
                # A partially invested first fill or a cash payout can leave
                # the first rung on the wrong side of the notional target.
                # Skip empty levels, without changing the grid increment.
                step = 1
                while True:
                    px = quote(self.last * (1 - d * step * 0.01), d)
                    if px <= 0:
                        break
                    n = lots((0.9 * self.capital * 100 / px - pos) * d)
                    if n:
                        sides.append(Intent(d, px, n, "balance"))
                        break
                    step += 1
            return sides
        if self.k == "daytrade":
            if index == 5 or self.stack and self.stack[0].day != self.days:
                if self.stack:
                    d = -self.stack[0].d
                    return [
                        Intent(
                            d,
                            aggressive(mark, d),
                            sum(t.n for t in self.stack),
                            "close_all",
                        )
                    ]
                return []
            return self.grid(fee)
        self.peak = max(mark, self.peak)
        return [o for o in self.grid(fee) if o.d == 1 or o.action == "close"]

    def filled(self, o, n, px, expense):
        super().filled(o, n, px, expense)
        if o.action == "balance":
            self.level = o.slot


class InventoryEngine(GridEngine):
    def __init__(self, *args, osc, **kwargs):
        super().__init__(*args, **kwargs)
        if self.key in EXTRA:
            self.policy = Inventory(self.key, self.capital, osc)
