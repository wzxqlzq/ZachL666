"""Use one payout for at most one rotation, then restore buy and hold."""

from .positive import PositiveEngine, Policy, PLANS
from .ladders import down

PULSE = {"drip": PLANS["drip"]} | {
    m + "pulse": Policy("pulse", m) for m in ("idle", "one", "even", "two")
}


class PayoutEngine(PositiveEngine):
    def __init__(self, *args, design, **kwargs):
        super().__init__(*args, design="drip", **kwargs)
        self.rule = PULSE[design]
        self.expiry = None
        self.redeploy = False

    def book_payout(self):
        if self.rule.fund != "pulse":
            return super().book_payout()
        super().book_payout()
        if not self.pending:
            if self.expiry is not None and (
                len(self.ledger) >= self.expiry
                or self.auction
                and any(
                    k.startswith("divReturn") for k in self.signals.get(self.day, ())
                )
            ):
                self.expiry = None
                self.pot = 0.0
                self.redeploy = True
            if self.dividend:
                if self.pot:
                    raise ValueError("Payout overlap")
                self.pot = self.dividend
                self.seed = round(self.seed + self.dividend, 2)
                self.expiry = len(self.ledger) + 5 + int(self.auction)
        if self.redeploy and not self.auction:
            if not self.dividend:
                mark = self.bars[self.vt].close_price
                self.invest(
                    "divReturn" + self.day, min(self.session.upper, down(mark * 1.02))
                )
            self.redeploy = False

    def execute(self, order, price):
        super().execute(order, price)
        if order.reference == "old":
            self.expiry = None
            self.pot = 0.0
            self.redeploy = True
