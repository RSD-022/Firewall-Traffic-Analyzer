"""Local SHAP explanations for the deployed tree-based firewall pipeline.

Explains one prediction as the model's predicted probability of one class
(output scale "probability"):  base_value + sum(signed contributions) == predict_proba(record)[class]
This identity is checked on every call and raises AdditivityError if violated.

Usage:
    bundle = build_explainer(pipeline, feature_columns)      # cache this
    expl = explain_prediction(bundle, one_row_dataframe)
    waterfall_figure(expl); force_plot_figure(expl); fallback_table(expl)

If SHAP is not installed, ExplanationUnavailable is raised and prediction is unaffected.
SHAP is not a causal finding, a security verdict, or proof of a reliable real-time decision.
"""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import pandas as pd
import scipy.sparse as sp
from sklearn.ensemble import RandomForestClassifier
from sklearn.pipeline import Pipeline
from sklearn.tree import DecisionTreeClassifier

OUTPUT_SCALE = "probability"
DEFAULT_TOLERANCE = 1e-6
MAX_BATCH_ROWS = 5000
DEFAULT_BATCH_ROWS = 500

EXPLANATION_DISCLAIMER = (
    "SHAP values describe how this model computes its output for this record. They are not a "
    "causal finding, not a ground-truth security verdict, and not proof that the decision would "
    "be reliable in real time. The data are completed-flow log records, and some features "
    "(durations, byte and packet counts) may only be known after the firewall decision."
)
RARE_CLASS_NOTE = (
    "The reset-both class is very rare (43 training and 11 test records) and the model detects "
    "only about one in ten of them. Treat explanations of this class, or of records that are "
    "close to it, with particular caution."
)
PORT_COLUMNS = ("Source Port", "Destination Port", "NAT Source Port", "NAT Destination Port")


class ExplanationUnavailable(RuntimeError):
    """SHAP is missing or the model type is not supported. Prediction still works."""


class AdditivityError(RuntimeError):
    """base value + contributions does not reproduce the model output."""


def shap_available() -> bool:
    return importlib.util.find_spec("shap") is not None


def _import_shap():
    try:
        return importlib.import_module("shap")
    except Exception as exc:
        raise ExplanationUnavailable(
            "SHAP is not available in this environment, so explanations are disabled. "
            "Predictions are not affected. Install the pinned 'shap' version to enable them."
        ) from exc


def model_fingerprint(path: Path | str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _encoded_to_raw(encoded_name: str, raw_columns: tuple[str, ...]) -> str:
    rest = encoded_name.split("__", 1)[1] if "__" in encoded_name else encoded_name
    matches = [c for c in raw_columns if rest == c or rest.startswith(c + "_")]
    if not matches:
        raise ExplanationUnavailable(
            f"Cannot map encoded feature '{encoded_name}' to any raw input column."
        )
    return max(matches, key=len)  # defensive: with this prefix rule there is normally exactly one match


def _dense(matrix: Any) -> np.ndarray:
    return matrix.toarray() if sp.issparse(matrix) else np.asarray(matrix, dtype=float)


def _class_last(shap_values: Any, n_classes: int) -> np.ndarray:
    if isinstance(shap_values, list):  # older SHAP: one array per class
        arr = np.stack([np.asarray(v) for v in shap_values], axis=-1)
    else:
        arr = np.asarray(shap_values)
    if arr.ndim != 3 or arr.shape[-1] != n_classes:
        raise ExplanationUnavailable(
            f"Unexpected SHAP output shape {arr.shape}; expected (rows, features, {n_classes})."
        )
    return arr


@dataclass(frozen=True)
class ExplainerBundle:
    pipeline: Pipeline
    explainer: Any
    raw_columns: tuple[str, ...]
    encoded_names: tuple[str, ...]
    class_labels: tuple[str, ...]
    encoded_to_raw: tuple[str, ...]
    group_matrix: np.ndarray       # (n_encoded, n_raw) 0/1 matrix used to sum contributions
    expected_value: np.ndarray     # (n_classes,)


def build_explainer(pipeline: Pipeline, feature_columns) -> ExplainerBundle:
    if not isinstance(pipeline, Pipeline) or len(pipeline.steps) < 2:
        raise ExplanationUnavailable("Expected a fitted scikit-learn Pipeline (preprocessing + classifier).")
    classifier = pipeline.steps[-1][1]
    if not isinstance(classifier, (DecisionTreeClassifier, RandomForestClassifier)):
        raise ExplanationUnavailable(
            f"Explanations are implemented for tree models only, not {type(classifier).__name__}."
        )
    shap = _import_shap()

    raw_columns = tuple(feature_columns)
    preprocessor = pipeline[:-1]
    encoded_names = tuple(str(n) for n in preprocessor.get_feature_names_out())
    mapping = tuple(_encoded_to_raw(n, raw_columns) for n in encoded_names)

    index = {c: i for i, c in enumerate(raw_columns)}
    group = np.zeros((len(encoded_names), len(raw_columns)))
    for row, raw in enumerate(mapping):
        group[row, index[raw]] = 1.0

    explainer = shap.TreeExplainer(classifier)
    expected = np.atleast_1d(np.asarray(explainer.expected_value, dtype=float))
    classes = tuple(str(c) for c in classifier.classes_)
    if expected.shape[0] != len(classes):
        raise ExplanationUnavailable("Explainer base values do not match the classifier classes.")
    return ExplainerBundle(pipeline, explainer, raw_columns, encoded_names, classes, mapping, group, expected)


def _as_bundle(obj, feature_columns):
    if isinstance(obj, ExplainerBundle):
        return obj
    if feature_columns is None:
        raise ValueError("feature_columns is required when a bare pipeline is passed.")
    return build_explainer(obj, feature_columns)


def _validate_frame(data: Any, raw_columns: tuple[str, ...], *, single: bool) -> pd.DataFrame:
    if isinstance(data, Mapping):
        data = pd.DataFrame([dict(data)])
    elif isinstance(data, pd.Series):
        data = data.to_frame().T
    if not isinstance(data, pd.DataFrame):
        raise ValueError("Input must be a DataFrame, a Series or a mapping of feature values.")
    if data.empty:
        raise ValueError("There are no data rows to explain.")
    if single and len(data) != 1:
        raise ValueError(f"Exactly one record is explained at a time (got {len(data)} rows).")
    if not data.columns.is_unique:
        raise ValueError("Duplicate column names are not supported.")
    missing = [c for c in raw_columns if c not in data.columns]
    if missing:
        raise ValueError("Required columns missing: " + ", ".join(missing))
    X = data.loc[:, list(raw_columns)].copy()
    for col in raw_columns:
        X[col] = pd.to_numeric(X[col], errors="coerce")
    if X.isna().any().any():
        bad = X.columns[X.isna().any()].tolist()
        raise ValueError("Missing or non-numeric values in: " + ", ".join(bad))
    if not bool(np.isfinite(X.to_numpy(dtype=float)).all()):
        raise ValueError("All input values must be finite numbers.")
    if (X < 0).any().any():
        raise ValueError("Traffic counters, durations and ports cannot be negative.")
    for col in PORT_COLUMNS:
        if col in X.columns and ((X[col] > 65535) | (X[col] % 1 != 0)).any():
            raise ValueError(f"{col} must contain integer ports between 0 and 65535.")
    return X.reset_index(drop=True)


@dataclass
class Explanation:
    predicted_class: str
    explained_class: str
    class_labels: tuple[str, ...]
    output_scale: str
    base_value: float
    model_score: float
    reconstructed_score: float
    additivity_error: float
    probabilities: dict[str, float]
    raw_values: dict[str, float]
    grouped: pd.DataFrame   # one row per raw feature: raw_value + summed signed contribution
    encoded: pd.DataFrame   # one row per encoded feature

    @property
    def feature_labels(self) -> list[str]:
        return self.grouped["feature"].tolist()

    @property
    def values(self) -> np.ndarray:
        return self.grouped["contribution"].to_numpy()

    def to_dict(self) -> dict[str, Any]:
        return {
            "predicted_class": self.predicted_class, "explained_class": self.explained_class,
            "output_scale": self.output_scale, "base_value": self.base_value,
            "model_score": self.model_score, "reconstructed_score": self.reconstructed_score,
            "additivity_error": self.additivity_error,
            "feature_labels": self.feature_labels, "values": self.values.tolist(),
        }


def explain_prediction(bundle, record, class_label=None, *, feature_columns=None,
                       tolerance: float = DEFAULT_TOLERANCE) -> Explanation:
    """Explain one record. class_label=None explains the predicted class."""
    b = _as_bundle(bundle, feature_columns)
    X = _validate_frame(record, b.raw_columns, single=True)

    probabilities = b.pipeline.predict_proba(X)[0]
    predicted = str(b.pipeline.predict(X)[0])
    if predicted not in b.class_labels:
        raise ExplanationUnavailable(f"Predicted class '{predicted}' is not in the classifier classes.")
    target = predicted if class_label is None else class_label
    if target not in b.class_labels:
        raise ValueError(f"Unknown class '{target}'. Expected one of {list(b.class_labels)}.")
    k = b.class_labels.index(target)

    encoded_row = _dense(b.pipeline[:-1].transform(X))               # one row only: cheap to densify
    sv = _class_last(b.explainer.shap_values(encoded_row), len(b.class_labels))
    contributions = sv[0, :, k]

    base = float(b.expected_value[k])
    reconstructed = base + float(contributions.sum())
    score = float(probabilities[k])
    error = abs(reconstructed - score)
    if error > tolerance:
        raise AdditivityError(
            f"base + contributions = {reconstructed:.8f} but the model score is {score:.8f} "
            f"(error {error:.2e} > {tolerance:.0e})."
        )

    raw_values = {c: float(X.iloc[0][c]) for c in b.raw_columns}
    encoded = pd.DataFrame({
        "encoded_feature": b.encoded_names, "raw_feature": b.encoded_to_raw,
        "encoded_value": encoded_row[0], "contribution": contributions,
    })
    summed = contributions @ b.group_matrix                         # signed sums, never absolute sums
    grouped = pd.DataFrame({
        "feature": list(b.raw_columns), "raw_value": [raw_values[c] for c in b.raw_columns],
        "contribution": summed,
    })
    grouped = grouped.reindex(grouped["contribution"].abs().sort_values(ascending=False).index).reset_index(drop=True)
    encoded = encoded.reindex(encoded["contribution"].abs().sort_values(ascending=False).index).reset_index(drop=True)

    return Explanation(
        predicted_class=predicted, explained_class=target, class_labels=b.class_labels,
        output_scale=OUTPUT_SCALE, base_value=base, model_score=score,
        reconstructed_score=reconstructed, additivity_error=error,
        probabilities={c: float(p) for c, p in zip(b.class_labels, probabilities)},
        raw_values=raw_values, grouped=grouped, encoded=encoded,
    )


def _shap_object(expl: Explanation, grouped: bool):
    shap = _import_shap()
    table = expl.grouped if grouped else expl.encoded
    if grouped:
        names, data = table["feature"].tolist(), table["raw_value"].to_numpy()
    else:
        names, data = table["encoded_feature"].tolist(), table["encoded_value"].to_numpy()
    return shap.Explanation(values=table["contribution"].to_numpy(), base_values=expl.base_value,
                            data=data, feature_names=names)


def waterfall_figure(expl: Explanation, *, grouped: bool = True, max_display: int = 10):
    shap = _import_shap()
    import matplotlib.pyplot as plt

    shap.plots.waterfall(_shap_object(expl, grouped), max_display=max_display, show=False)
    fig = plt.gcf()
    fig.axes[0].set_title(
        f"Contribution towards / away from '{expl.explained_class}' (probability)", fontsize=10)
    return fig


def force_plot_figure(expl: Explanation, *, grouped: bool = True, contribution_threshold: float = 0.02):
    shap = _import_shap()
    import matplotlib.pyplot as plt

    table = expl.grouped if grouped else expl.encoded
    names = table["feature"] if grouped else table["encoded_feature"]
    data = table["raw_value"] if grouped else table["encoded_value"]
    result = shap.force_plot(
        expl.base_value, table["contribution"].to_numpy(), features=data.to_numpy(),
        feature_names=names.tolist(), matplotlib=True, show=False,
        contribution_threshold=contribution_threshold, figsize=(14, 3.2),
    )
    return result if hasattr(result, "savefig") else plt.gcf()


def fallback_table(expl: Explanation, top_n: int = 10) -> pd.DataFrame:
    t = expl.grouped.head(top_n).copy()
    t["effect"] = np.where(
        t["contribution"] > 0, f"towards '{expl.explained_class}'",
        np.where(t["contribution"] < 0, f"away from '{expl.explained_class}'", "no effect"))
    return t[["feature", "raw_value", "contribution", "effect"]].reset_index(drop=True)


def _bounded_sample(X: pd.DataFrame, max_rows: int, random_state: int) -> pd.DataFrame:
    if max_rows < 1 or max_rows > MAX_BATCH_ROWS:
        raise ValueError(f"max_rows must be between 1 and {MAX_BATCH_ROWS}.")
    return X if len(X) <= max_rows else X.sample(n=max_rows, random_state=random_state)


def global_importance(bundle, X: pd.DataFrame, *, feature_columns=None,
                      max_rows: int = DEFAULT_BATCH_ROWS, random_state: int = 42) -> pd.DataFrame:
    b = _as_bundle(bundle, feature_columns)
    sample = _bounded_sample(_validate_frame(X, b.raw_columns, single=False), max_rows, random_state)
    encoded = _dense(b.pipeline[:-1].transform(sample))
    sv = _class_last(b.explainer.shap_values(encoded), len(b.class_labels))
    predicted = np.array([b.class_labels.index(str(p)) for p in b.pipeline.predict(sample)])
    picked = sv[np.arange(len(sample)), :, predicted]
    per_raw = picked @ b.group_matrix
    return pd.DataFrame({
        "feature": list(b.raw_columns),
        "mean_abs_contribution": np.abs(per_raw).mean(axis=0),
        "mean_signed_contribution": per_raw.mean(axis=0),
        "rows_explained": len(sample),
    }).sort_values("mean_abs_contribution", ascending=False).reset_index(drop=True)


def additivity_report(bundle, X: pd.DataFrame, *, feature_columns=None,
                      max_rows: int = DEFAULT_BATCH_ROWS, random_state: int = 42) -> pd.DataFrame:
    b = _as_bundle(bundle, feature_columns)
    sample = _bounded_sample(_validate_frame(X, b.raw_columns, single=False), max_rows, random_state)
    encoded = _dense(b.pipeline[:-1].transform(sample))
    sv = _class_last(b.explainer.shap_values(encoded), len(b.class_labels))
    proba = b.pipeline.predict_proba(sample)
    err = np.abs(b.expected_value[None, :] + sv.sum(axis=1) - proba)
    return pd.DataFrame({"class": list(b.class_labels), "max_abs_error": err.max(axis=0),
                         "mean_abs_error": err.mean(axis=0), "rows_checked": len(sample)})
