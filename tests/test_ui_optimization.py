"""Tests for src/ui_optimization.py (fixtures follow the layout written by src/optuna_experiments.py)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ui_optimization import (  # noqa: E402
    comparison_table,
    convergence_frame,
    environment_table,
    format_params,
    load_optimization_results,
    model_label,
)

REAL_DIR = ROOT / "reports" / "optuna"


def _write_fixture(folder: Path) -> None:
    pd.DataFrame([
        dict(model="decision_tree_reference", cv_macro_f1=0.8478, cv_macro_f1_std=0.0379,
             cv_balanced_accuracy=0.81, cv_rare_recall=0.25, cv_rare_precision=0.9,
             elapsed_seconds=0.0, completed_trials=0,
             best_params=json.dumps({"max_depth": 20, "min_samples_leaf": 1})),
        dict(model="random_forest_optuna", cv_macro_f1=0.8479, cv_macro_f1_std=0.0380,
             cv_balanced_accuracy=0.82, cv_rare_recall=0.3, cv_rare_precision=0.8,
             elapsed_seconds=120.5, completed_trials=15,
             best_params=json.dumps({"n_estimators": 150, "max_depth": 12})),
        dict(model="xgboost_optuna", cv_macro_f1=0.80, cv_macro_f1_std=0.05,
             cv_balanced_accuracy=0.79, cv_rare_recall=0.2, cv_rare_precision=0.7,
             elapsed_seconds=98.1, completed_trials=15,
             best_params=json.dumps({"learning_rate": 0.1})),
    ]).to_csv(folder / "comparison.csv", index=False)
    pd.DataFrame([dict(model=m, fold=k, macro_f1=0.8 + 0.01 * k, balanced_accuracy=0.8,
                       rare_recall=0.2, rare_precision=0.9, rare_support=9)
                  for m in ("decision_tree_reference", "random_forest_optuna", "xgboost_optuna")
                  for k in range(1, 6)]).to_csv(folder / "best_fold_scores.csv", index=False)
    (folder / "environment.json").write_text(json.dumps(
        dict(python="3.14.4", sklearn="1.9.1", optuna="4.0", xgboost="3.0", numpy="2.5", pandas="3.1",
             seed=42, train_rows=45736, folds=5, trials_requested=15, timeout_seconds_per_study=600,
             estimator_jobs=2, scope="Training-only CV; optimized CV scores are selection estimates.")))
    for name, scores in (("random_forest_trials.csv", [0.70, 0.75, None, 0.74, 0.80]),
                         ("xgboost_trials.csv", [0.60, 0.65, 0.64, 0.70, 0.69])):
        rows = [dict(number=i, value=v, state="FAIL" if v is None else "COMPLETE", params_x=i)
                for i, v in enumerate(scores)]
        pd.DataFrame(rows).to_csv(folder / name, index=False)


class LoadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        _write_fixture(self.dir)

    def tearDown(self):
        self.tmp.cleanup()

    def test_valid_files_load(self):
        data = load_optimization_results(self.dir)
        self.assertEqual(len(data["comparison"]), 3)
        self.assertEqual(set(data["trials"]), {"random_forest_optuna", "xgboost_optuna"})

    def test_each_missing_file_is_reported(self):
        for name in ("comparison.csv", "best_fold_scores.csv", "environment.json",
                     "random_forest_trials.csv", "xgboost_trials.csv"):
            path = self.dir / name
            content = path.read_bytes()
            path.unlink()
            with self.assertRaises(ValueError, msg=name):
                load_optimization_results(self.dir)
            path.write_bytes(content)

    def test_missing_column_is_reported(self):
        frame = pd.read_csv(self.dir / "comparison.csv").drop(columns=["cv_macro_f1"])
        frame.to_csv(self.dir / "comparison.csv", index=False)
        with self.assertRaises(ValueError):
            load_optimization_results(self.dir)

    def test_incomplete_environment_is_reported(self):
        (self.dir / "environment.json").write_text(json.dumps({"python": "3.14"}))
        with self.assertRaises(ValueError):
            load_optimization_results(self.dir)

    def test_broken_json_is_reported(self):
        (self.dir / "environment.json").write_text("{not json")
        with self.assertRaises(ValueError):
            load_optimization_results(self.dir)


class HelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        _write_fixture(Path(self.tmp.name))
        self.data = load_optimization_results(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_convergence_ignores_failed_trials_and_never_decreases(self):
        frame = convergence_frame(self.data["trials"]["random_forest_optuna"])
        self.assertEqual(list(frame["number"]), [0, 1, 3, 4])
        self.assertEqual(list(frame["best_so_far"]), [0.70, 0.75, 0.75, 0.80])

    def test_comparison_table_has_difference_and_readable_parameters(self):
        table = comparison_table(self.data["comparison"])
        self.assertEqual(table["Model"].iloc[0], "Decision Tree (current model, reference)")
        self.assertAlmostEqual(table["Difference vs reference"].iloc[0], 0.0)
        self.assertAlmostEqual(table["Difference vs reference"].iloc[2], 0.80 - 0.8478)
        self.assertEqual(table["Best parameters"].iloc[1], "max_depth=12, n_estimators=150")

    def test_environment_table(self):
        table = environment_table(self.data["env"])
        self.assertIn("Python", list(table["Setting"]))
        self.assertIn("3.14.4", list(table["Value"]))

    def test_format_params_variants(self):
        self.assertEqual(format_params(None), "")
        self.assertEqual(format_params(float("nan")), "")
        self.assertEqual(format_params({"b": 2, "a": 1}), "a=1, b=2")
        self.assertEqual(format_params("not json"), "not json")

    def test_unknown_model_keeps_its_name(self):
        self.assertEqual(model_label("something_new"), "something_new")


@unittest.skipUnless((REAL_DIR / "comparison.csv").is_file(), "reports/optuna/comparison.csv not found")
class RealFilesTests(unittest.TestCase):
    def test_real_study_files_are_understood(self):
        data = load_optimization_results(REAL_DIR)
        models = set(data["comparison"]["model"])
        self.assertIn("decision_tree_reference", models)
        self.assertTrue(models >= {"random_forest_optuna", "xgboost_optuna"})
        for frame in data["trials"].values():
            self.assertGreater(len(convergence_frame(frame)), 0)
        self.assertEqual(len(comparison_table(data["comparison"])), len(data["comparison"]))


if __name__ == "__main__":
    unittest.main()
