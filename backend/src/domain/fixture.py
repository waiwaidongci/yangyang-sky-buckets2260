"""Generate the deterministic synthetic observation batch."""
import numpy as np


def observation(i, rng):
    shade = rng.uniform(15, 82)
    light = np.clip(rng.lognormal(6.45, 0.52) * (1 - shade / 145), 15, 2650)
    return {"light_umol": light, "shade_pct": shade}


def sample_rows():
    rng = np.random.default_rng(557)
    rows = []
    for i in range(180):
        measurements = observation(i, rng)
        values = {key: value.item() if isinstance(value, np.generic) else value for key, value in measurements.items()}
        rows.append({"id": f"sky-buc-{i + 1:03d}", **values})
    return rows
