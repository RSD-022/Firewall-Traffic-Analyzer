"""Tests for src/explainability.py (SHAP explanation engine).

Tests that need SHAP are skipped (not failed) when SHAP is not installed; the
missing-dependency test always runs.
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import matplotlib
matplotlib.use("Agg")  # headless

import joblib
import numpy as np
import pandas as pd
from sklearn.pipeline import Pipeline
from sklearn.tree import DecisionTreeClassifier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import explainability as xai  # noqa: E402
from src.models import CLASS_LABELS, build_model  # noqa: E402
from src.preprocessing import get_feature_columns, make_preprocessor  # noqa: E402

FEATURES = get_feature_columns("full")
HAS_SHAP = xai.shap_available()
ARTIFACT = ROOT / "models" / "firewall_pipeline.joblib"


def synthetic_frame(n: int = 900, seed: int = 0):
    rng = np.random.default_rng(seed)
    dest = rng.choice(np.array([80, 443, 445, 53, 3389]), size=n)
    elapsed = rng.integers(0, 400, size=n)
    sent = rng.integers(1, 5000, size=n)
    received = rng.integers(0, 5000, size=n)
    pk_s = rng.integers(1, 40, size=n)
    pk_r = rng.integers(0, 40, size=n)
    X = pd.DataFrame({
        "Source Port": rng.choice([1024, 50000, 51000, 52000], size=n),
        "Destination Port": dest,
        "NAT Source Port": np.where(dest == 445, 0, rng.choice([2000, 3000, 4000], size=n)),
        "NAT Destination Port": np.where(dest == 445, 0, dest),
        "Bytes": sent + received, "Bytes Sent": sent, "Bytes Received": received,
        "Packets": pk_s + pk_r, "Elapsed Time (sec)": elapsed,
        "pkts_sent": pk_s, "pkts_received": pk_r,
    })[FEATURES]
    y = np.select([dest == 445, (dest == 3389) & (elapsed > 200), elapsed == 0],
                  ["drop", "reset-both", "deny"], default="allow")
    return X, pd.Series(y)


def fitted_tree() -> Pipeline:
    X, y = synthetic_frame()
    model = Pipeline([("preprocessing", make_preprocessor("full")),
                      ("classifier", DecisionTreeClassifier(max_depth=7, random_state=42))])
    return model.fit(X, y)


@unittest.skipUnless(HAS_SHAP, "shap is not installed")
class ExplanationEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.X, cls.y = synthetic_frame()
        cls.pipe = fitted_tree()
        cls.bundle = xai.build_explainer(cls.pipe, FEATURES)

    def row(self, i: int = 0) -> pd.DataFrame:
        return self.X.iloc[[i]]

    # class mapping
    def test_default_class_is_the_predicted_class(self):
        for i in range(0, 60, 7):
            e = xai.explain_prediction(self.bundle, self.row(i))
            self.assertEqual(e.predicted_class, self.pipe.predict(self.row(i))[0])
            self.assertEqual(e.explained_class, e.predicted_class)

    def test_every_class_matches_its_predict_proba_column(self):
        proba = self.pipe.predict_proba(self.row(3))[0]
        for k, label in enumerate(self.pipe.classes_):
            e = xai.explain_prediction(self.bundle, self.row(3), class_label=label)
            self.assertAlmostEqual(e.model_score, proba[k], places=12)
            self.assertAlmostEqual(e.reconstructed_score, proba[k], places=6)

    def test_class_labels_follow_the_classifier_order(self):
        self.assertEqual(list(self.bundle.class_labels), [str(c) for c in self.pipe.classes_])

    # feature alignment
    def test_every_encoded_feature_maps_to_one_raw_column(self):
        b = self.bundle
        self.assertEqual(len(b.encoded_names), self.pipe[:-1].transform(self.row()).shape[1])
        self.assertTrue(set(b.encoded_to_raw) <= set(FEATURES))
        np.testing.assert_array_equal(b.group_matrix.sum(axis=1), np.ones(len(b.encoded_names)))

    def test_nat_ports_are_not_confused_with_plain_ports(self):
        mapping = dict(zip(self.bundle.encoded_names, self.bundle.encoded_to_raw))
        for name, raw in mapping.items():
            if "NAT Source Port" in name:
                self.assertEqual(raw, "NAT Source Port")
            if "NAT Destination Port" in name:
                self.assertEqual(raw, "NAT Destination Port")

    def test_grouped_table_has_each_raw_feature_once_and_sums_signed_values(self):
        e = xai.explain_prediction(self.bundle, self.row(5))
        self.assertEqual(sorted(e.grouped["feature"]), sorted(FEATURES))
        self.assertAlmostEqual(e.grouped["contribution"].sum(), e.encoded["contribution"].sum(), places=12)
        self.assertEqual(e.raw_values["Destination Port"], float(self.row(5)["Destination Port"].iloc[0]))

    # additivity
    def test_additivity_holds_for_every_class_on_a_sample(self):
        report = xai.additivity_report(self.bundle, self.X, max_rows=300)
        self.assertEqual(set(report["class"]), set(self.bundle.class_labels))
        self.assertLess(report["max_abs_error"].max(), 1e-6)

    def test_reconstruction_equals_base_plus_contributions(self):
        e = xai.explain_prediction(self.bundle, self.row(11))
        self.assertAlmostEqual(e.reconstructed_score, e.base_value + e.values.sum(), places=12)
        self.assertEqual(e.output_scale, "probability")

    def test_additivity_violation_is_reported(self):
        with self.assertRaises(xai.AdditivityError):
            xai.explain_prediction(self.bundle, self.row(2), tolerance=-1.0)

    # invalid input
    def test_invalid_inputs_raise_value_error(self):
        good = self.row()
        cases = {
            "missing column": good.drop(columns=["Bytes"]), "two rows": self.X.iloc[:2],
            "empty": good.iloc[0:0], "nan": good.assign(Bytes=np.nan),
            "text": good.assign(Bytes="many"), "negative": good.assign(Bytes=-1),
            "infinite": good.assign(Bytes=np.inf),
            "port too large": good.assign(**{"Source Port": 70000}),
            "fractional port": good.assign(**{"Destination Port": 80.5}),
        }
        for name, data in cases.items():
            with self.subTest(name):
                with self.assertRaises(ValueError):
                    xai.explain_prediction(self.bundle, data)

    def test_unknown_class_label_is_rejected(self):
        with self.assertRaises(ValueError):
            xai.explain_prediction(self.bundle, self.row(), class_label="allowed")

    def test_mapping_input_is_accepted(self):
        e = xai.explain_prediction(self.bundle, self.row(4).iloc[0].to_dict())
        self.assertEqual(e.predicted_class, self.pipe.predict(self.row(4))[0])

    def test_bare_pipeline_requires_feature_columns(self):
        with self.assertRaises(ValueError):
            xai.explain_prediction(self.pipe, self.row())
        e = xai.explain_prediction(self.pipe, self.row(), feature_columns=FEATURES)
        self.assertLess(e.additivity_error, 1e-6)

    # bounded batches
    def test_batch_size_is_capped(self):
        with self.assertRaises(ValueError):
            xai.global_importance(self.bundle, self.X, max_rows=xai.MAX_BATCH_ROWS + 1)
        g = xai.global_importance(self.bundle, self.X, max_rows=100)
        self.assertEqual(int(g["rows_explained"].iloc[0]), 100)
        self.assertEqual(sorted(g["feature"]), sorted(FEATURES))
        self.assertTrue((g["mean_abs_contribution"] >= 0).all())

    # plots and fallback
    def test_plots_and_fallback_table(self):
        import matplotlib.pyplot as plt
        e = xai.explain_prediction(self.bundle, self.row(8))
        for grouped in (True, False):
            self.assertTrue(hasattr(xai.waterfall_figure(e, grouped=grouped), "savefig"))
            plt.close("all")
            self.assertTrue(hasattr(xai.force_plot_figure(e, grouped=grouped), "savefig"))
            plt.close("all")
        table = xai.fallback_table(e, top_n=5)
        self.assertEqual(list(table.columns), ["feature", "raw_value", "contribution", "effect"])
        self.assertEqual(len(table), 5)
        self.assertTrue(table["effect"].str.contains(e.explained_class).any())


class NoShapRequiredTests(unittest.TestCase):
    def test_missing_dependency_is_reported_and_prediction_still_works(self):
        pipe = fitted_tree()
        X, _ = synthetic_frame()
        with mock.patch.dict(sys.modules, {"shap": None}):  # makes `import shap` fail
            with self.assertRaises(xai.ExplanationUnavailable):
                xai.build_explainer(pipe, FEATURES)
        self.assertEqual(len(pipe.predict(X.head(3))), 3)

    def test_unsupported_model_is_rejected(self):
        X, y = synthetic_frame()
        knn = build_model("KNN", "full").fit(X, y)
        with self.assertRaises(xai.ExplanationUnavailable):
            xai.build_explainer(knn, FEATURES)

    def test_non_pipeline_is_rejected(self):
        with self.assertRaises(xai.ExplanationUnavailable):
            xai.build_explainer(DecisionTreeClassifier(), FEATURES)

    def test_model_fingerprint_is_stable_and_content_based(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a.bin", Path(tmp) / "b.bin"
            a.write_bytes(b"model-v1")
            b.write_bytes(b"model-v2")
            self.assertEqual(xai.model_fingerprint(a), xai.model_fingerprint(a))
            self.assertNotEqual(xai.model_fingerprint(a), xai.model_fingerprint(b))

    def test_disclaimer_mentions_the_required_limits(self):
        text = xai.EXPLANATION_DISCLAIMER.lower()
        self.assertIn("causal", text)
        self.assertIn("verdict", text)
        self.assertIn("real time", text)
        self.assertIn("reset-both", xai.RARE_CLASS_NOTE)


@unittest.skipUnless(HAS_SHAP and ARTIFACT.exists(), "shap or the model artifact is not available")
class DeployedArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pipe = joblib.load(ARTIFACT)  # trusted artifact from this repository only
        cls.bundle = xai.build_explainer(cls.pipe, FEATURES)
        cls.X, _ = synthetic_frame(n=50)

    def test_class_order_matches_project_labels(self):
        self.assertEqual(list(self.bundle.class_labels), CLASS_LABELS)

    def test_explanation_reconstructs_the_probability(self):
        for i in range(10):
            e = xai.explain_prediction(self.bundle, self.X.iloc[[i]])
            self.assertLess(e.additivity_error, 1e-6)
            self.assertEqual(e.predicted_class, self.pipe.predict(self.X.iloc[[i]])[0])


if __name__ == "__main__":
    unittest.main()
