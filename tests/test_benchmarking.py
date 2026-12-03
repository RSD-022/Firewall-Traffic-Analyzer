"""Deterministic correctness tests: no machine-dependent speed thresholds."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd
import pytest
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier

from src.benchmarking import (make_batches, make_operations, measure_operations,
                              sample_rss, sha256, summarize)


def test_summary_units_and_throughput():
    s = summarize([100, 200, 300], 10)
    assert s["mean_us"] == 200
    assert s["median_us"] == 200
    assert s["mean_us_per_flow"] == 20
    assert s["flows_per_second"] == 50000
    assert s["p95_us"] == pytest.approx(290)
    assert s["p99_us"] == pytest.approx(298)


@pytest.mark.parametrize("times,size", [([], 1), ([0], 1), ([np.nan], 1), ([1], 0)])
def test_invalid_timings(times, size):
    with pytest.raises(ValueError):
        summarize(times, size)


def test_reproducible_sampling_without_replacement():
    df = pd.DataFrame({"x": range(50)})
    a, b = make_batches(df, 10, 2), make_batches(df, 10, 2)
    for x, y in zip(a, b):
        pd.testing.assert_frame_equal(x, y)
        assert x["x"].is_unique
    assert not a[0].equals(a[1])
    with pytest.raises(ValueError):
        make_batches(df, 51)


def test_warmup_not_counted_and_calls_rotated():
    seen = []
    times = measure_operations([lambda: seen.append(0), lambda: seen.append(1)], 2, 5)
    assert seen == [0, 1, 0, 1, 0, 1, 0]
    assert times.shape == (5,)
    assert (times > 0).all()


def test_operations_use_fitted_pipeline_and_leave_inputs_unchanged():
    X = pd.DataFrame({"x": range(12), "y": range(12, 24)})
    y = ["allow"]*6 + ["deny"]*6
    pipe = Pipeline([("preprocessing", StandardScaler()),
                     ("classifier", DecisionTreeClassifier(random_state=42))]).fit(X, y)
    batches = make_batches(X, 5, 2)
    copies = [b.copy() for b in batches]
    def app_predict(model, b, cols):
        return b.assign(predicted=model.predict(b[cols]))
    ops = make_operations(pipe, batches, app_predict)
    assert set(ops) == {"preprocessing", "classifier_only", "pipeline_predict", "app_inference"}
    for i, b in enumerate(batches):
        expected = pipe.predict(b)
        np.testing.assert_array_equal(ops["classifier_only"][i](), expected)
        np.testing.assert_array_equal(ops["pipeline_predict"][i](), expected)
        np.testing.assert_array_equal(ops["app_inference"][i]()["predicted"], expected)
        pd.testing.assert_frame_equal(b, copies[i])


def test_rss_sampler_returns_consistent_observed_values():
    with sample_rss() as result:
        x = bytearray(1024*1024)
        assert len(x) == 1024*1024
    assert result["samples"] >= 2
    assert result["sampled_peak_bytes"] >= result["baseline_bytes"] > 0
    assert result["sampled_peak_bytes"] >= result["end_bytes"] > 0


def test_hash_changes_with_content(tmp_path):
    f = tmp_path / "model.bin"
    f.write_bytes(b"a")
    first = sha256(f)
    f.write_bytes(b"b")
    assert sha256(f) != first
