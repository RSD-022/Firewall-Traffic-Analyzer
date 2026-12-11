from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from statistical_tests import (
    shapiro_by_action,
    mann_whitney_actions,
)


def make_data():
    return pd.DataFrame({
        "Action": ["deny"] * 5 + ["reset-both"] * 5,
        "Bytes": [
            1, 2, 3, 4, 5,
            10, 11, 12, 13, 14,
        ],
    })


def test_shapiro_returns_each_action():

    result = shapiro_by_action(make_data())

    assert set(result["Action"]) == {
        "deny",
        "reset-both",
    }


def test_shapiro_valid_statistics():

    result = shapiro_by_action(make_data())

    assert result["W"].between(0, 1).all()
    assert result["p_value"].between(0, 1).all()


def test_shapiro_limits_sample_size():

    df = pd.DataFrame({
        "Action": ["allow"] * 6000,
        "Bytes": np.arange(6000),
    })

    result = shapiro_by_action(df)

    assert result.iloc[0]["Sample size"] == 5000


def test_shapiro_is_reproducible():

    df = pd.DataFrame({
        "Action": ["allow"] * 6000,
        "Bytes": np.arange(6000),
    })

    a = shapiro_by_action(df, seed=42)
    b = shapiro_by_action(df, seed=42)

    pd.testing.assert_frame_equal(a, b)


def test_shapiro_skips_constant_group():

    df = pd.DataFrame({
        "Action": ["deny"] * 5,
        "Bytes": [1] * 5,
    })

    result = shapiro_by_action(df)

    assert result.empty


def test_mann_whitney_effect_size():

    result = mann_whitney_actions(make_data())

    assert result["U"] == pytest.approx(0.0)

    assert result[
        "Rank-biserial correlation"
    ] == pytest.approx(-1.0)


def test_mann_whitney_valid_p_value():

    result = mann_whitney_actions(make_data())

    assert 0 <= result["p_value"] <= 1


def test_mann_whitney_deduplication():

    df = make_data()
    repeated = pd.concat([df, df], ignore_index=True)

    a = mann_whitney_actions(df)
    b = mann_whitney_actions(repeated)

    assert a == b


def test_mann_whitney_missing_group():

    df = make_data()
    df = df[df["Action"] == "deny"]

    with pytest.raises(ValueError):
        mann_whitney_actions(df)
