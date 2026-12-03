"""Reproducible offline flow-classification benchmark (no fitting or model writes).
Run from the repository root: python -m src.benchmarking
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import gc
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import threading
import time

import joblib
import numpy as np
import pandas as pd
import psutil
import sklearn
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "models/firewall_pipeline.joblib"
METADATA = ROOT / "models/metadata.json"
DATA = ROOT / "data/processed/train.csv"
OUT = ROOT / "reports/performance"
DEFAULT_SIZES = (1, 10, 100, 1000, 10000)
SEED = 42
MIB = 1024**2


def sha256(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def make_batches(frame, size, n_batches=5, seed=SEED):
    """Deterministic independent draws without replacement within a batch."""
    if not 1 <= size <= len(frame) or n_batches < 1:
        raise ValueError("Invalid batch size or number of batches")
    return [frame.sample(n=size, random_state=seed+i).reset_index(drop=True)
            for i in range(n_batches)]


def measure_operations(operations, warmup=10, repeats=50):
    """Rotate prepared callable inputs; time calls only, in microseconds."""
    if not operations or warmup < 0 or repeats < 1:
        raise ValueError("Invalid operations or repetition count")
    for i in range(warmup):
        operations[i % len(operations)]()
    times = []
    for i in range(repeats):
        start = time.perf_counter_ns()
        result = operations[i % len(operations)]()
        elapsed = time.perf_counter_ns() - start
        times.append(elapsed / 1000.0)
        del result
    return np.asarray(times, dtype=float)


def summarize(times_us, batch_size):
    a = np.asarray(times_us, dtype=float)
    if a.ndim != 1 or not len(a) or not np.isfinite(a).all() or (a <= 0).any() or batch_size < 1:
        raise ValueError("Expected positive finite timings and batch size")
    mean = float(a.mean())
    return {"batch_size": batch_size, "repeats": len(a),
            "mean_us": mean, "median_us": float(np.median(a)),
            "std_us": float(a.std(ddof=1)) if len(a) > 1 else 0.0,
            "p95_us": float(np.percentile(a, 95)),
            "p99_us": float(np.percentile(a, 99)), "min_us": float(a.min()),
            "max_us": float(a.max()), "mean_us_per_flow": mean / batch_size,
            "flows_per_second": batch_size * 1e6 / mean}


def load_inputs():
    meta = json.loads(METADATA.read_text(encoding="utf-8"))
    columns = meta["feature_columns"]
    frame = pd.read_csv(DATA, usecols=columns).loc[:, columns]
    return meta, frame


def make_operations(model, batches, app_predict):
    """Compare isolated stages and the real app inference helper."""
    pre = model[:-1]
    classifier = model.steps[-1][1]
    encoded = [pre.transform(b) for b in batches]
    for b, z in zip(batches, encoded):
        np.testing.assert_array_equal(model.predict(b), classifier.predict(z))
    cols = list(batches[0].columns)
    return {
        "preprocessing": [lambda b=b: pre.transform(b) for b in batches],
        "classifier_only": [lambda z=z: classifier.predict(z) for z in encoded],
        "pipeline_predict": [lambda b=b: model.predict(b) for b in batches],
        "app_inference": [lambda b=b: app_predict(model, b, cols) for b in batches],
    }


@contextmanager
def sample_rss(interval_s=0.001):
    """Sample current-process RSS; a sampled peak is a lower bound, not exact."""
    process = psutil.Process()
    baseline = process.memory_info().rss
    stats = {"baseline_bytes": baseline, "sampled_peak_bytes": baseline,
             "end_bytes": baseline, "samples": 1}
    stop = threading.Event()
    def sample():
        rss = process.memory_info().rss
        stats["sampled_peak_bytes"] = max(stats["sampled_peak_bytes"], rss)
        stats["samples"] += 1
        return rss
    def worker():
        while not stop.wait(interval_s):
            sample()
    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    try:
        yield stats
    finally:
        stop.set()
        thread.join()
        stats["end_bytes"] = sample()


def memory_measurement(size, repeats=20):
    """Run in a fresh subprocess for each batch size, separately from timing."""
    from src.inference import predict_dataframe
    meta, frame = load_inputs()
    batch = make_batches(frame, size, 1)[0]
    del frame
    gc.collect()
    with threadpool_limits(limits=1):
        with sample_rss() as load:
            model = joblib.load(MODEL)  # trusted project artifact only
        gc.collect()
        # No warm-up here: include first inference allocation as well as repeats.
        with sample_rss() as infer:
            for _ in range(repeats):
                result = predict_dataframe(model, batch, meta["feature_columns"])
                del result
    def mib(n): return n / MIB
    return {"batch_size": size, "repeats": repeats, "sampling_interval_ms": 1,
            "before_model_load_mib": mib(load["baseline_bytes"]),
            "after_model_load_mib": mib(load["end_bytes"]),
            "model_load_sampled_peak_mib": mib(load["sampled_peak_bytes"]),
            "model_load_rss_delta_mib": mib(load["end_bytes"] - load["baseline_bytes"]),
            "before_inference_mib": mib(infer["baseline_bytes"]),
            "inference_sampled_peak_mib": mib(infer["sampled_peak_bytes"]),
            "inference_sampled_peak_delta_mib": mib(infer["sampled_peak_bytes"] - infer["baseline_bytes"]),
            "after_inference_mib": mib(infer["end_bytes"]),
            "load_samples": load["samples"], "inference_samples": infer["samples"]}


def cpu_name():
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def git_output(*args):
    try:
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def run_benchmark(sizes=DEFAULT_SIZES, warmup=10, repeats=50, n_batches=5,
                  memory_repeats=20, output=OUT):
    from src.inference import predict_dataframe
    if warmup < 0 or repeats < 1 or n_batches < 1 or memory_repeats < 1:
        raise ValueError("Invalid benchmark configuration")
    meta, frame = load_inputs()
    sizes = tuple(sizes)
    if not sizes or len(set(sizes)) != len(sizes) or any(s < 1 or s > len(frame) for s in sizes):
        raise ValueError("Batch sizes must be unique, positive, and fit in the input dataset")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    model_hash = sha256(MODEL)
    env = {"timestamp_utc": datetime.now(timezone.utc).isoformat(),
           "git_commit": git_output("rev-parse", "HEAD"),
           "git_status_at_start": git_output("status", "--short"),
           "benchmark_sha256": sha256(Path(__file__)),
           "model_name": meta["model_name"], "model_sha256": model_hash,
           "model_file_bytes": MODEL.stat().st_size, "model_file_mib": MODEL.stat().st_size / MIB,
           "data_path": str(DATA.relative_to(ROOT)), "data_sha256": sha256(DATA),
           "data_rows": len(frame), "features": meta["feature_columns"],
           "cpu": cpu_name(), "logical_cores": psutil.cpu_count(),
           "physical_cores": psutil.cpu_count(logical=False),
           "ram_total_mib": psutil.virtual_memory().total / MIB,
           "os": platform.platform(), "python": platform.python_version(),
           "sklearn": sklearn.__version__, "numpy": np.__version__, "pandas": pd.__version__,
           "joblib": joblib.__version__, "psutil": psutil.__version__,
           "seed": SEED, "batch_sizes": list(sizes), "warmup": warmup,
           "repeats": repeats, "distinct_batches_per_size": n_batches,
           "memory_repeats": memory_repeats, "threadpool_limit": 1,
           "scope": "Offline flow classification; no packet forwarding, training, SHAP, CSV parsing or browser rendering.",
           "memory_scope": "Fresh subprocess per size, sampled process RSS at 1 ms; not exact peak or model-only allocation.",
           "latency_scope": "Warm model; input batches prepared outside timer; app_inference includes validation, predict, predict_proba and output construction.",
           "throughput_definition": "batch_size * 1e6 / mean_us; sequential flow records/s"}
    summary, samples = [], []
    with threadpool_limits(limits=1):
        model = joblib.load(MODEL)
        # Isolated model-load measurements (warm OS cache possible).
        load_times = measure_operations([lambda: joblib.load(MODEL)], warmup=1, repeats=5)
        env["model_load_median_ms"] = float(np.median(load_times) / 1000)
        for size in sizes:
            batches = make_batches(frame, size, n_batches)
            operations = make_operations(model, batches, predict_dataframe)
            for stage, calls in operations.items():
                times = measure_operations(calls, warmup, repeats)
                summary.append({"stage": stage, **summarize(times, size)})
                samples.extend({"stage": stage, "batch_size": size, "iteration": i+1,
                                "batch_index": i % n_batches, "latency_us": float(t)}
                               for i, t in enumerate(times))
            del batches, operations
    del model, frame
    gc.collect()
    # Separate RSS run; does not pollute latency timing.
    mem = []
    for size in sizes:
        raw = subprocess.check_output([sys.executable, "-m", "src.benchmarking",
                                       "--memory-worker", str(size),
                                       "--memory-repeats", str(memory_repeats)],
                                      cwd=ROOT, text=True)
        mem.append(json.loads(raw))
    if sha256(MODEL) != model_hash:
        raise RuntimeError("Model artifact changed during benchmark")
    df = pd.DataFrame(summary)
    df.to_csv(output / "latency_benchmark.csv", index=False)
    df[["stage", "batch_size", "repeats", "mean_us_per_flow", "flows_per_second"]].to_csv(
        output / "throughput_benchmark.csv", index=False)
    pd.DataFrame(samples).to_csv(output / "latency_samples.csv", index=False)
    pd.DataFrame(mem).to_csv(output / "memory_benchmark.csv", index=False)
    (output / "environment.json").write_text(json.dumps(env, indent=2), encoding="utf-8")
    return df


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, default=DEFAULT_SIZES)
    parser.add_argument("--warmup", type=int, default=10)
    parser.add_argument("--repeats", type=int, default=50)
    parser.add_argument("--batches", type=int, default=5)
    parser.add_argument("--memory-repeats", type=int, default=20)
    parser.add_argument("--output", type=Path, default=OUT)
    parser.add_argument("--memory-worker", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.memory_worker is not None:
        print(json.dumps(memory_measurement(args.memory_worker, args.memory_repeats)))
        return
    result = run_benchmark(args.sizes, args.warmup, args.repeats, args.batches,
                           args.memory_repeats, args.output)
    print(result[["stage", "batch_size", "median_us", "p95_us", "flows_per_second"]].to_string(index=False))
    print(f"Results written to {args.output}")


if __name__ == "__main__":
    main()
