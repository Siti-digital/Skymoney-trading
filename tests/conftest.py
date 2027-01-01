import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    """Every test gets an empty account and no way to reach the internet."""
    monkeypatch.setenv("SKYMONEY_HOME", str(tmp_path))
    from skymoney import config, db, edition, net, vault
    from skymoney.data import universe
    # Most tests are about the whole engine, real orders included. tests/test_server.py switches the lock back on.
    monkeypatch.setattr(edition, "TEST_ONLY", False)
    config._cache = None
    universe._looking[:] = [-1e9, None]
    db.close()
    vault._memory.clear()
    monkeypatch.setattr(vault, "_backend", lambda: None)

    def offline(*a, **k):
        raise AssertionError("A test tried to use the network")
    monkeypatch.setattr(net, "_session", offline)
    monkeypatch.setattr(net, "race", offline)
    yield
    db.close()


def make_panel(days=700, names=12, seed=1, drift=0.0003):
    from skymoney.data.prices import Panel
    rng = np.random.default_rng(seed)
    index = pd.bdate_range("2022-01-03", periods=days)
    market = rng.normal(drift, 0.009, days)
    r = market[:, None] * rng.uniform(0.6, 1.4, names) + rng.normal(0, 0.014, (days, names))
    close = 100 * np.exp(np.cumsum(r, axis=0)) * rng.uniform(0.5, 20, names)
    open_ = np.vstack([close[0], close[:-1]]) * np.exp(rng.normal(0, 0.004, (days, names)))
    high = np.maximum(open_, close) * np.exp(np.abs(rng.normal(0, 0.006, (days, names))))
    low = np.minimum(open_, close) * np.exp(-np.abs(rng.normal(0, 0.006, (days, names))))
    volume = rng.lognormal(14, 0.5, (days, names))
    f = lambda x: pd.DataFrame(x, index, [f"S{i}" for i in range(names)])  # noqa: E731
    return Panel(f(open_), f(high), f(low), f(close), f(volume), pd.Series(20000 * np.exp(np.cumsum(market)), index))


@pytest.fixture(scope="session")
def panel():
    return make_panel()
