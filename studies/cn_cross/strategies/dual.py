"""Separate constraints for risk, capital per order and capital per name."""

from studies.cn_cross.strategies.funding import Budget, Credit, lots
from studies.cn_cross.strategies.pyramid import Ladder


def spec(r, c, *, step=0.5, stock=0.0, schedule=None):
    scales = schedule if schedule else (1.0,) * 4
    return dict(
        risks=[r * x for x in scales],
        caps=[c * x for x in scales],
        step=step,
        stock=stock,
        anchor=bool(schedule),
    )


GRID = {
    "D": spec(0.005, 0.05),
    "R": spec(0.005, 1.0),
    "DS": spec(0.005, 0.05, step=0.0),
    "D20": spec(0.005, 0.05, stock=0.2),
    "H25": spec(0.005, 0.025),
    "H75": spec(0.005, 0.075),
    "H10": spec(0.005, 0.10),
    "Q25": spec(0.0025, 0.025),
    "Q50": spec(0.0025, 0.05),
    "Q75": spec(0.0025, 0.075),
    "Q10": spec(0.0025, 0.10),
    "L": spec(0.00125, 0.05),
    "G": spec(0.0075, 0.05),
    "J": spec(0.01, 0.05),
    "single": spec(0.01, 0.20, step=0.0, schedule=(1.0, 0.0, 0.0, 0.0)),
    "equal": spec(0.01, 0.20, schedule=(0.25,) * 4),
    "decay": spec(0.01, 0.20, schedule=(0.4, 0.3, 0.2, 0.1)),
}


def limit(policy, j, prev, first, price, n, held):
    e = min(first, prev) if policy["anchor"] else prev
    risk = lots(e * policy["risks"][j], 2 * n)
    amount = lots(e * policy["caps"][j], price)
    target = min(risk, amount)
    if policy["stock"]:
        target = min(target, max(0, lots(prev * policy["stock"], price) - held))
    return target


class Opening(Credit):
    def opening_limit(self, sig, px):
        return limit(
            GRID[self.name],
            0,
            self.account.curve[-1]["equity"],
            sig.equity,
            px,
            sig.stop_distance / 2,
            0,
        )


class Dual(Budget):
    def __init__(self, cfg, h, schedule, events, case, mode):
        super().__init__(cfg, h, schedule, events, case, mode)
        assert not self.credit
        self.policy = GRID[mode]
        self.b = Opening(self.market, self.a, mode)

    def new_ticket(self, d, sig, order):
        return Ladder(
            d,
            sig.stop_distance / 2,
            self.policy["step"],
            order.requested,
            sig.equity,
            [(order.fill_price, order.filled)],
        )

    def quote(self, t, px, stop):
        target = limit(
            self.policy,
            len(t.legs),
            self.a.curve[-1]["equity"],
            t.equity,
            px,
            t.n,
            sum(q for _, q in t.legs),
        )
        cash = lots(self.a.cash, px * 1.0005)
        return min(target, cash), max(stop, px - 2 * t.n), cash, target
