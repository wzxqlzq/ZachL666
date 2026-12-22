"""Offline regression checks for the compact reader, missing bars and raw precision."""

from decimal import Decimal
from pathlib import Path
import sys
import unittest

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))
from bars import DAILY_SCALES, MINUTE, as_frame, decode, encode
from binance_um import FIELDS, integers
from download import check_aggregates, parquet, rollup


class TestBars(unittest.TestCase):
    def test_round_trip_with_gap(self):
        # The second bar has no trades. No synthetic bar may be inserted at +1m.
        arr = np.array(
            [
                [1567965420000, 1567965540000, 1567965600000],
                [10000, 9950, 9950],
                [10100, 9950, 10000],
                [9940, 9950, 9900],
                [9950, 9950, 9990],
                [2000, 0, 10],
                [19900000, 0, 99200],
                [20, 0, 2],
                [1000, 0, 5],
                [9950000, 0, 49500],
            ],
            dtype="<i8",
        )
        for values in [arr, arr[:, :1], arr[:, 1:2]]:
            restored = decode(encode(values))
            np.testing.assert_array_equal(restored, values)
            df = as_frame(restored)
            self.assertEqual(len(df), values.shape[1])
            self.assertEqual(df["open"][0], Decimal(int(values[1, 0])) / 100)
        self.assertEqual(
            as_frame(arr)["open_time"].to_physical()[1] - arr[0, 0], 2 * MINUTE
        )
        hour, counts = rollup(arr, 60 * MINUTE)
        self.assertEqual(counts.tolist(), [2, 1])
        self.assertEqual(check_aggregates(hour, hour, counts), [])
        other = hour.copy()
        other[6, 0] += 1
        self.assertEqual(
            check_aggregates(other, hour, counts)[0]["fields"], ["quote_volume"]
        )

    def test_exact_daily_precision(self):
        df = pl.DataFrame(
            [
                [
                    "1567900800000",
                    "10000",
                    "11000",
                    "9000",
                    "10000",
                    "28617.525",
                    "1567987199999",
                    "286175252.41143996",
                    "234",
                    "2000",
                    "20000000",
                    "0",
                ]
            ],
            orient="row",
            schema=dict.fromkeys(FIELDS, pl.String),
        )
        with self.assertRaisesRegex(ValueError, "unexpected precision"):
            integers(df)
        day = integers(df, scales=DAILY_SCALES)
        frame = as_frame(day, DAILY_SCALES)
        self.assertEqual(frame["quote_volume"][0], Decimal("286175252.41143996"))
        self.assertTrue(parquet(frame))


if __name__ == "__main__":
    unittest.main()
