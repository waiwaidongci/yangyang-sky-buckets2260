"""Fit empirical lighting bands and measure occupancy on untouched readings."""
import numpy as np

from src.domain.numeric import matrix, number


def evaluate(rows, params):
    values = matrix(rows, ["light_umol"]).ravel()
    holdout = np.arange(len(rows)) % 5 == 0
    training = values[~holdout]
    bounds = np.unique(np.quantile(training, np.linspace(0, 1, params.bins + 1)))
    if len(bounds) < 3:
        raise ValueError("Too few distinct lighting quantiles for useful bands.")
    buckets = np.searchsorted(bounds[1:-1], values, side="right")
    occupancy = np.bincount(buckets[holdout], minlength=len(bounds) - 1)
    return {
        "metrics": {"min_bin_share": number(occupancy.min() / occupancy.sum()), "effective_bins": len(bounds) - 1},
        "diagnostics": {"boundary_umol": list(map(number, bounds)), "holdout_occupancy": occupancy.tolist()},
        "records": [
            {"id": row["id"], "light_bucket": int(bucket) + 1, "light_umol": number(value),
             "held_out": bool(test), "review": bool(value < bounds[0] or value > bounds[-1])}
            for row, bucket, value, test in zip(rows, buckets, values, holdout)
        ],
    }
