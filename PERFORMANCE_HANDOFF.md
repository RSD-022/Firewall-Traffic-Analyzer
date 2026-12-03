# RSD22 — Performance benchmark handoff

Copy `src/benchmarking.py`, `tests/test_benchmarking.py`, and `notebooks/08_performance_benchmark.ipynb` into the existing Firewall-Traffic-Analyzer checkout. Do not replace existing files or models. This starter provides code, not fabricated benchmark results. Run it against the trusted repository artifact with the validated project environment.

## Smoke test (separate output folder)
From the repository root, activate `.venv`, run `python -m pip check`, then:

```bash
python -m pytest tests/test_benchmarking.py -q
python -m src.benchmarking --sizes 1 10 --warmup 2 --repeats 3 --batches 2 --memory-repeats 3 --output /tmp/firewall-perf-smoke
```

## Final run
Select your `.venv` kernel in Notebook 08, close other heavy applications, and run every cell from top to bottom. Alternatively execute `python -m src.benchmarking` and set `RUN_BENCHMARK = False` in Notebook 08 before running all cells to generate figures without duplicating the run. Preserve actual outputs. Do not run Optuna or other CPU-intensive jobs on this PC concurrently.

## File contracts for RSD09 (UI)
- `reports/performance/latency_benchmark.csv`: 20 rows (4 stages × 5 batch sizes). `stage`, `batch_size`, `repeats`, `mean_us`, `median_us`, `std_us`, `p95_us`, `p99_us`, `min_us`, `max_us`, `mean_us_per_flow`, `flows_per_second`. The timings are microseconds PER BATCH except `mean_us_per_flow`.
- `throughput_benchmark.csv`: stage, batch_size, repeats, mean_us_per_flow, flows_per_second. Show `pipeline_predict` and `app_inference` as distinct series. The latter includes validation and score generation; neither includes the browser nor CSV parsing.
- `memory_benchmark.csv`: one row per batch size; plot before_inference_mib and inference_sampled_peak_mib (process RSS). Also provide model-load RSS delta and file size from environment.json. Label sampled peak, not exact peak.
- `environment.json`: model and data hashes, model file size, Python/library versions, hardware, sampling protocol, benchmark scope. Display hardware and timestamp with measured results.
- `latency_samples.csv`: raw per-call samples; useful for distribution plots and verification.
- `figures/`: four generated PNGs. No sample numbers are supplied. If result files are absent or model hash mismatches, show 'benchmark unavailable/stale' instead of inventing values. Do not run benchmark during page load.

## RSD02 (report)
Describe the protocol, actual observed results, sample-based peak RSS limitations, and what throughput means. Add the figures and table, acknowledge that the project predicts completed flow records, not individual packets on a live gateway. Keep old timing CSV as historical and distinguish methods.

## Final check
Run `python -m pytest -q`, `python -m pip check`, and inspect `git status --short` and `git diff --check`. The new unit tests do not assert hardware-specific speed thresholds. Verify all five sizes, all four stages, 50 samples per stage/size, the actual environment JSON and four plots. Model, training/test data, and model metrics must not change. SHAP is deliberately not benchmarked in this version. Coordinate shared requirements changes with RSD20.
