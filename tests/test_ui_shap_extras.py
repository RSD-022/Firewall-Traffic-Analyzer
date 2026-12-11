"""Tests for src/ui_shap_extras.py: pure helpers always, real SHAP checks when available."""
import importlib.util
import json
import sys
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ui_shap_extras import (  # noqa: E402
    BATCH_STATE_KEY,
    BATCH_WIDGET_KEYS,
    batch_state_is_current,
    clear_batch_state,
    compute_global_importance,
    importance_table,
    make_batch_state,
    record_for_row,
    row_summary,
    upload_digest,
)

FEATURES = ["Bytes", "Packets"]
MODEL = ROOT / "models" / "firewall_pipeline.joblib"
META = ROOT / "models" / "metadata.json"
TEST = ROOT / "data" / "processed" / "test.csv"
HAVE_SHAP = importlib.util.find_spec("shap") is not None
REAL = HAVE_SHAP and MODEL.is_file() and META.is_file() and TEST.is_file()


def _frame():
    return pd.DataFrame({"Bytes": [10, 20, 30], "Packets": [1, 2, 3], "Action": ["allow", "deny", "drop"]})


def _output():
    return pd.DataFrame({"Bytes": [10, 20, 30], "Packets": [1, 2, 3], "Predicted Action": ["allow", "deny", "deny"],
                         "Highest model score (uncalibrated)": [1.0, 0.9, 0.6]})


class ImportanceTableTests(unittest.TestCase):
    def test_sorted_and_renamed(self):
        raw = pd.DataFrame({"feature": ["a", "b", "c"], "mean_abs_contribution": [0.1, 0.5, 0.3],
                            "mean_signed_contribution": [0.0, -0.1, 0.2], "rows_explained": [9, 9, 9]})
        table = importance_table(raw)
        self.assertEqual(list(table["Feature"]), ["b", "c", "a"])
        self.assertEqual(list(table.columns), ["Feature", "Mean |contribution|", "Mean signed contribution"])

    def test_missing_columns_are_rejected(self):
        with self.assertRaises(ValueError):
            importance_table(pd.DataFrame({"feature": ["a"]}))


class UploadDigestTests(unittest.TestCase):
    def test_same_content_same_digest(self):
        self.assertEqual(upload_digest(b"abc"), upload_digest(b"abc"))

    def test_different_content_different_digest(self):
        self.assertNotEqual(upload_digest(b"abc"), upload_digest(b"abd"))


class BatchStateTests(unittest.TestCase):
    def setUp(self):
        self.state = make_batch_state("u1", "m1", FEATURES, _frame(), _output())

    def test_state_keeps_only_the_model_features(self):
        self.assertEqual(list(self.state["X"].columns), FEATURES)

    def test_state_is_a_copy(self):
        df = _frame()
        state = make_batch_state("u1", "m1", FEATURES, df, _output())
        df.loc[0, "Bytes"] = 999
        self.assertEqual(state["X"].loc[0, "Bytes"], 10)

    def test_current_only_for_same_upload_model_and_features(self):
        self.assertTrue(batch_state_is_current(self.state, "u1", "m1", FEATURES))
        self.assertFalse(batch_state_is_current(self.state, "u2", "m1", FEATURES))
        self.assertFalse(batch_state_is_current(self.state, "u1", "m2", FEATURES))
        self.assertFalse(batch_state_is_current(self.state, "u1", "m1", ["Bytes"]))
        self.assertFalse(batch_state_is_current(None, "u1", "m1", FEATURES))

    def test_row_summary_has_prediction_score_and_observed_label(self):
        row = row_summary(self.state, 2).iloc[0]
        self.assertEqual(row["Predicted action"], "deny")
        self.assertEqual(row["Observed label (uploaded)"], "deny")
        self.assertAlmostEqual(row["Highest model score (uncalibrated)"], 0.9)

    def test_observed_label_absent_when_csv_has_no_action(self):
        state = make_batch_state("u", "m", FEATURES, _frame().drop(columns="Action"), _output())
        self.assertNotIn("Observed label (uploaded)", row_summary(state, 1).columns)

    def test_row_numbers_are_validated(self):
        for bad in (0, 4, -1):
            with self.assertRaises(ValueError):
                row_summary(self.state, bad)
            with self.assertRaises(ValueError):
                record_for_row(self.state, bad)

    def test_record_for_row_is_one_row_of_features(self):
        record = record_for_row(self.state, 3)
        self.assertEqual(record.shape, (1, 2))
        self.assertEqual(int(record["Bytes"].iloc[0]), 30)

    def test_clear_removes_state_and_widget_values(self):
        session = {BATCH_STATE_KEY: self.state, "other": 1}
        for key in BATCH_WIDGET_KEYS:
            session[key] = 5
        clear_batch_state(session)
        self.assertEqual(session, {"other": 1})


@unittest.skipUnless(REAL, "needs shap, the model, metadata and data/processed/test.csv")
class RealShapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import joblib
        from explainability import build_explainer

        cls.features = json.loads(META.read_text(encoding="utf-8"))["feature_columns"]
        cls.model = joblib.load(MODEL)
        cls.bundle = build_explainer(cls.model, cls.features)

    def test_one_non_negative_row_per_feature(self):
        raw = compute_global_importance(self.bundle, TEST, self.features, max_rows=200, seed=42)
        table = importance_table(raw)
        self.assertEqual(sorted(table["Feature"]), sorted(self.features))
        self.assertTrue((table["Mean |contribution|"] >= 0).all())
        self.assertEqual(int(raw["rows_explained"].iloc[0]), 200)

    def test_same_seed_gives_the_same_result(self):
        a = compute_global_importance(self.bundle, TEST, self.features, max_rows=100, seed=42)
        b = compute_global_importance(self.bundle, TEST, self.features, max_rows=100, seed=42)
        pd.testing.assert_frame_equal(a, b)

    def test_selected_record_explanation_reconstructs_the_score(self):
        from explainability import explain_prediction

        X = pd.read_csv(TEST, usecols=self.features).head(3)
        state = make_batch_state("u", "m", self.features, X, pd.DataFrame({"Predicted Action": ["a"] * 3}))
        explanation = explain_prediction(self.bundle, record_for_row(state, 2))
        self.assertLess(explanation.additivity_error, 1e-6)


if __name__ == "__main__":
    unittest.main()
