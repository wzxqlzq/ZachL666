"""Accrue overnight USD borrowing on ACT/360. No compounding within a month."""

from datetime import timedelta


def accrue(account, previous, day):
    # Simulation cash already includes the liability for accrued interest.
    # Add unpaid intra-month interest back only for the purpose of determining principal.
    pending = getattr(account, "unpaid", 0.0)
    while previous < day:
        principal = max(0.0, -account.cash - pending)
        amount = principal * account.cfg.interest / 360
        account.cash -= amount
        account.interest += amount
        pending += amount
        if principal:
            account.income.append(
                dict(date=day, symbol="USD", amount=-amount, reason="interest")
            )
        following = previous + timedelta(days=1)
        if following.month != previous.month:
            pending = 0.0
        previous = following
    account.unpaid = pending
