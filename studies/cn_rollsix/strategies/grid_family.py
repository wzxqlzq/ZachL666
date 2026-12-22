"""One rule per family. Prices in integer fen, cash budgets in CNY."""

from dataclasses import dataclass
from collections import deque
from math import floor, ceil
from statistics import pstdev, fmean
from .rollsix import WilderATR

# No parameter grid. Each policy appears exactly once.
PLANS = {
    "cash": ("对照", "持有不复投", "建仓后红利留现金"),
    "drip": ("对照", "直接复投", "所有红利到账后直接复投"),
    "idle": ("对照", "留钱不交易", "留10%现金，其余建仓，红利复投"),
    "delay": ("对照", "第五日复投", "只等到含到账日的第五个交易日再买"),
    "fixed": ("锚点", "固定等差", "首日10点价作锚，固定每格初始价差1%"),
    "ratio": ("锚点", "固定等比", "首价上下按1.01的正负幂报价"),
    "roll": ("锚点", "成交滚动", "每次成交后按成交价上下1%挂下一格"),
    "morning": ("锚点", "日内重置", "每日首根30分钟高低均价重画等差格"),
    "mean": ("锚点", "均线网格", "前20日收盘均价为锚，每格1%"),
    "vwap": ("锚点", "成交均价网格", "以每日首30分钟成交额除成交量为锚"),
    "atr": ("波动", "ATR网格", "每日首根中点为锚，一格为30分钟ATR(84)"),
    "boll": ("波动", "布林带网格", "前20日均价为锚，一格为一个总体标准差"),
    "channel": ("波动", "通道网格", "前20日最高和最低收盘之间等分六格"),
    "widen": ("档距", "逐级加宽", "初始锚点上下累计1%、3%、6%"),
    "multi": ("档距", "多重网格", "1%、2%、4%三套独立配对，各回初始锚点平仓"),
    "value": ("数量", "每档等金额", "按初始本金的1/30定额开档，平档还原股数"),
    "heavy": ("数量", "越跌越买", "买入浅至深1比2比3，上涨卖出镜像"),
    "light": ("数量", "先重后轻", "浅至深3比2比1，上涨卖出镜像"),
    "double": ("数量", "有限倍增", "浅至深1比2比4，合计不超过三档总量"),
    "average": ("退出", "均价整批退出", "按同侧持仓加权成交均价反向1%全部平档"),
    "keep": ("退出", "利润留股", "按配对净回款买足整手，或只卖回收本金所需股数"),
    "turn": ("确认", "拐点确认", "越过格线后30分钟收盘自极值反向半格再下单"),
    "filter": (
        "确认",
        "顺势过滤网格",
        "前10日均价高于30日暂停新卖档，低于时暂停新买档",
    ),
    "trend": ("顺势", "顺势金字塔", "首价上方每涨1%加一档，数量3比2比1，回落一格减档"),
    "break": (
        "顺势",
        "突破加仓",
        "30分钟收盘越过前20日高收盘加仓，再涨1%加档，跌破前10日低收盘退出",
    ),
    "long": ("单向", "正T阶梯", "每日首根中点下方分档低买，反弹一格卖旧股"),
    "reverse": ("单向", "反T阶梯", "全额建仓，首根中点上方分档卖出，跌一格原量接回"),
    "buyback": ("单向", "反T增股", "全额建仓，反T卖出净款回落一格全部买回整手"),
    "balance": ("再平衡", "恒定比例", "10点股仓偏离90%至少1个百分点则买卖至90%"),
    "constant": (
        "再平衡",
        "恒定市值",
        "10点股票市值偏离初始90%本金至少1%本金则恢复目标",
    ),
    "fall": ("建仓", "回撤分批建仓", "余下10%按首价下方1%、2%、3%分三份只买不卖"),
    "time": ("建仓", "按月分批建仓", "余下10%在接下来三个月首个交易日分批投入"),
    "divtime": ("股息", "股息分时买入", "红利及建仓余款按连续三个交易日等额分批"),
    "divgrid": (
        "股息",
        "股息阶梯低吸",
        "红利按到账日10点价下1%、2%、3%依次买，第五日补齐",
    ),
}
CONTROLS = {k for k, (g, *_) in PLANS.items() if g == "对照"}
FULL = {"cash", "drip", "delay", "reverse", "buyback", "divtime", "divgrid"}
PAYOUT = {"delay", "divtime", "divgrid"}
SCHEDULE = {"time", "fall"}
CONFIRM = {"turn", "trend", "break"}
DAILY = {"constant", "balance"}


def prior_baseline(k):
    return "drip" if k in FULL else "idle"


def fen(p):
    return round(p * 100)


def quote(x, d):
    return floor(x + 1e-8) if d == 1 else ceil(x - 1e-8)


def lots(q):
    return max(0, floor(q / 100 + 1e-9) * 100)


def split(unit, weights, i):
    a = sum(weights[:i])
    return lots(unit * 3 * (a + weights[i]) / sum(weights)) - lots(
        unit * 3 * a / sum(weights)
    )


def aggressive(close, d):
    return floor(close * 1.02 + 1e-8) if d == 1 else ceil(close * 0.98 - 1e-8)


@dataclass(frozen=True, slots=True)
class Info:
    mark: int
    mid: float
    atr: float
    mean: float
    sigma: float
    hi: float
    lo: float
    fast: float
    slow: float
    low10: float
    vwap: float


def indicators(bars, prior, sessions):
    w = WilderATR(84)
    closes = deque(maxlen=30)
    for b, c in prior:
        w.push(b)
        if c:
            closes.append(fen(c))
    by_day = {}
    for i, b in enumerate(bars):
        a = w.push(b) * 100
        if i % 8:
            continue
        d = str(b.datetime.date())
        if sessions[d].dividend:
            closes = deque((p - 100 * sessions[d].dividend for p in closes), maxlen=30)
        t = list(closes)[-20:]
        v = b.turnover / b.volume * 100
        if not fen(b.low_price) - 1 <= v <= fen(b.high_price) + 1:
            raise ValueError((d, v, b.low_price, b.high_price))
        by_day[d] = Info(
            fen(b.close_price),
            (fen(b.high_price) + fen(b.low_price)) / 2,
            a,
            fmean(t),
            pstdev(t),
            max(t),
            min(t),
            fmean(t[-10:]),
            fmean(closes),
            min(t[-10:]),
            v,
        )
        # Official close enters only the next session's indicators.
        closes.append(fen(sessions[d].close))
    return by_day


@dataclass(slots=True)
class Intent:
    d: int
    px: int
    n: int
    action: str
    target: float = 0
    slot: int = -1
    frac: float = 0


@dataclass(slots=True)
class Tranche:
    d: int
    n: int
    price: float
    target: float
    paid: float
    slot: int
    day: int


class Family:
    def __init__(self, k, capital):
        self.k = k
        self.capital = capital
        self.stack = []
        self.start = None
        self.days = 0
        self.cursor = 0
        self.dates = set()
        self.completed = 0
        self.longest = 0
        self.saved = 0
        self.arms = {}
        self.last = 0
        self.cash_edge = 0.0
        self.flat_pairs = 0

    def begin(self, info, div, day):
        self.q = info
        self.days += 1
        self.today = day
        self.arms.clear()
        if self.start is None:
            self.start = self.last = info.mark
            self.unit = lots(self.capital * 100 / 30 / self.start)
            self.step = self.start * 0.01
            self.dates.add(day[:7])
        else:
            self.start -= div * 100
            self.last -= div * 100
            for t in self.stack:
                t.price -= div * 100
                t.target -= div * 100
                t.paid = round(t.paid - (t.n * div if t.d > 0 else 0), 2)
        if self.k == "time" and day[:7] not in self.dates:
            self.dates.add(day[:7])

    def edges(self, d):
        k, q = self.k, self.q
        base = self.start
        step = self.step
        if k in {"morning", "long", "reverse", "buyback", "atr"}:
            base = q.mid
            step = q.atr if k == "atr" else base * 0.01
        elif k in {"mean", "boll"}:
            base = q.mean
            step = q.sigma if k == "boll" else base * 0.01
        elif k == "vwap":
            base = q.vwap
            step = base * 0.01
        elif k == "channel":
            base = (q.hi + q.lo) / 2
            step = (q.hi - q.lo) / 6
        elif k == "ratio":
            return [base * 1.01 ** (-d * i) for i in range(4)]
        stride = (0, 1, 3, 6) if k == "widen" else (0, 1, 2, 3)
        return [base - d * i * max(1, step) for i in stride]

    def amount(self, idx, px):
        if self.k == "value":
            return lots(self.capital * 100 / 30 / px)
        weights = {
            "heavy": (1, 2, 3),
            "light": (3, 2, 1),
            "double": (1, 2, 4),
            "trend": (3, 2, 1),
        }
        return (
            split(self.unit, weights[self.k], idx) if self.k in weights else self.unit
        )

    def close(self, t, raw, fee):
        d = -t.d
        px = quote(raw, d)
        n = t.n
        if self.k in {"keep", "buyback"}:
            price = px / 100
            if d == 1:
                n = lots(t.paid / price)
                while n and n * price + fee(d, n, px) > t.paid + 1e-7:
                    n -= 100
                n = max(n, t.n)
            else:
                n = lots(t.paid / price)
                while n < t.n and n * price - fee(d, n, px) < t.paid - 1e-7:
                    n += 100
                n = min(n, t.n)
        return Intent(d, px, n, "close", slot=t.slot)

    def grid(self, fee):
        k = self.k
        i = len(self.stack)
        t = self.stack[-1] if i else None
        orders = []
        if k == "multi":
            busy = {t.slot: t for t in self.stack}
            for d in (1, -1):
                for j, m in enumerate((1, 2, 4)):
                    if j in busy:
                        if busy[j].d == -d:
                            orders.append(self.close(busy[j], self.start, fee))
                        continue
                    if not t or t.d == d:
                        orders.append(
                            Intent(
                                d,
                                quote(self.start - d * m * self.step, d),
                                self.unit,
                                "open",
                                self.start,
                                j,
                            )
                        )
                        break
            return sorted(orders, key=lambda x: (x.action != "close", -x.slot))
        if t:
            if k == "average":
                n = sum(g.n for g in self.stack)
                p = sum(g.price * g.n for g in self.stack) / n
                orders.append(
                    Intent(-t.d, quote(p * (1 + 0.01 * t.d), -t.d), n, "close_all")
                )
            else:
                target = self.last * (1 + t.d * 0.01) if k == "roll" else t.target
                orders.append(self.close(t, target, fee))
        if i < 3:
            for d in (t.d,) if t else (1, -1):
                if (k == "long" and d < 0) or (k in {"reverse", "buyback"} and d > 0):
                    continue
                if k == "filter" and (self.q.fast - self.q.slow) * d < 0:
                    continue
                edge = self.edges(d)
                px = quote(
                    self.last * (1 - 0.01 * d) if k == "roll" else edge[i + 1], d
                )
                if t and (t.price - px) * d < 1 - 1e-8 and k != "roll":
                    continue
                orders.append(Intent(d, px, self.amount(i, px), "open", edge[i], i))
        return orders

    def signals(self, mark, hi, low, fee):
        k = self.k
        depth = len(self.stack)
        if k == "turn":
            for o in self.grid(fee):
                d = o.d
                x = low if d == 1 else hi
                if (o.px - x) * d >= 0:
                    self.arms[d] = min(self.arms.get(d, x * d), x * d)
                if d in self.arms and mark * d - self.arms[d] >= self.step / 2:
                    o.px = aggressive(mark, d)
                    return [o]
            return []
        if k == "trend":
            if depth and mark <= self.start + (depth - 1) * self.step:
                return [Intent(-1, aggressive(mark, -1), self.stack[-1].n, "close")]
            if depth < 3 and mark >= self.start + (depth + 1) * self.step:
                return [
                    Intent(1, aggressive(mark, 1), self.amount(depth, mark), "open")
                ]
        elif k == "break":
            if depth and mark < self.q.low10:
                return [
                    Intent(
                        -1,
                        aggressive(mark, -1),
                        sum(t.n for t in self.stack),
                        "close_all",
                    )
                ]
            if depth < 3 and (
                mark > self.q.hi if not depth else mark >= self.stack[-1].price * 1.01
            ):
                return [Intent(1, aggressive(mark, 1), self.unit, "open")]
        return []

    def proposals(self, index, mark, hi, low, pos, cash, fee):
        k = self.k
        if k in CONTROLS or k in PAYOUT:
            return []
        if k in DAILY:
            if index:
                return []
            value = pos * mark / 100
            ref = self.capital if k == "constant" else cash + value
            delta = 0.9 * ref - value
            if abs(delta) < ref * 0.01:
                return []
            d = 1 if delta > 0 else -1
            return [
                Intent(d, aggressive(mark, d), lots(abs(delta) * 100 / mark), "balance")
            ]
        if k in SCHEDULE:
            if self.cursor >= 3:
                return []
            if k == "time" and (index or self.cursor >= len(self.dates) - 1):
                return []
            px = (
                aggressive(mark, 1)
                if k == "time"
                else quote(self.start - (self.cursor + 1) * self.step, 1)
            )
            return [Intent(1, px, lots(self.capital * 100 / 30 / px), "invest")]
        if k in CONFIRM:
            return self.signals(mark, hi, low, fee)
        return self.grid(fee)

    def filled(self, o, n, px, expense):
        self.arms.clear()
        self.last = px
        net = round(n * px / 100 + o.d * expense, 2)
        if o.action == "open":
            self.stack.append(Tranche(o.d, n, px, o.target, net, o.slot, self.days))
        elif o.action == "invest":
            self.cursor += 1
        elif o.action.startswith("close"):
            if o.action == "close_all":
                closed, self.stack = self.stack, []
            elif self.k == "multi":
                closed = [
                    self.stack.pop(
                        next(j for j, t in enumerate(self.stack) if t.slot == o.slot)
                    )
                ]
            else:
                closed = [self.stack.pop()]
            if any(g.d == o.d for g in closed):
                raise ValueError("wrong direction")
            base = sum(g.n for g in closed)
            self.saved += o.d * (n - base)
            self.longest = max(self.longest, max(self.days - g.day for g in closed))
            self.completed += len(closed)
            self.cash_edge += o.d * (sum(g.paid for g in closed) - net)
            self.flat_pairs += 1
