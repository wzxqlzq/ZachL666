"""Small synthetic checks for event-time boundaries, labels and denominators."""

from unittest import TestCase, main
from outcomes import stats, subset, tag


def sample(
    high, profit, sessions=20, status="fixed_stop", entry="2022-01-04", closed=True
):
    q = dict(
        entry=entry,
        exit="2022-02-08" if closed else "",
        peak_pct=high,
        net_pct=profit,
        pnl=profit * 10,
        reason=status,
        sessions=sessions,
    )
    for k in (30, 50, 100):
        q[f"day{k}"] = "2022-01-18" if high >= k else ""
    q.update(tag(q))
    return q


class TestOutcomes(TestCase):
    def test_boundary(self):
        self.assertEqual(sample(10.0, -1.0)["low"], 0)
        self.assertEqual(sample(9.99, -1.0)["low"], 1)
        self.assertEqual(sample(5.0, -1.0)["fast"], 1)
        self.assertEqual(sample(5.0, -1.0, 21)["fast"], 0)
        self.assertEqual(sample(5.0, -1.0, 19, "breakdown")["fast"], 0)
        self.assertEqual(sample(4.0, 2.0)["low_loss"], 0)

    def test_open_excluded(self):
        row = stats(
            [sample(5.0, 1.0), sample(31.0, -2.0), sample(150.0, 120.0, closed=False)]
        )
        self.assertEqual((row["closed"], row["open"]), (2, 1))
        self.assertEqual((row["peak30"], row["net30"], row["peak100"]), (1, 0, 0))
        self.assertEqual(
            (row["low_pct"], row["loss_pct"], row["low_loss_pct"]), (50, 50, 0)
        )
        self.assertEqual((row["losses"], row["pnl"]), (-20, -10))

    def test_entry_split(self):
        all_entries = [sample(120.0, 101.0, entry="2021-12-31"), sample(5.0, -4.0)]
        self.assertEqual(stats(subset(all_entries, "2022+"))["low_loss_pct"], 100)
        self.assertEqual(stats(subset(all_entries, "2017-21"))["net100"], 1)
        self.assertEqual(stats(subset(all_entries, "full"))["loss_pct"], 50)

    def test_empty(self):
        self.assertEqual(stats([])["low_pct"], "")
        self.assertEqual(stats([sample(3.0, 1.0, closed=False)])["closed"], 0)


if __name__ == "__main__":
    main()
