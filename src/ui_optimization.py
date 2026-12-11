"""Optuna / XGBoost comparison dashboard.

Reads the files written by src/optuna_experiments.py (reports/optuna/). It never runs a study.
The loading and table helpers are pure (no Streamlit calls) and unit-tested.
"""
from __future__ import annotations

import json
from pathlib import Path
import hashlib

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

MODEL_LABELS = {
    "decision_tree_reference": "Decision Tree (current model, reference)",
    "random_forest_optuna": "Random Forest (Optuna TPE)",
    "xgboost_optuna": "XGBoost (Optuna TPE)",
}
REFERENCE_MODEL = "decision_tree_reference"
TRIAL_FILES = {
    "random_forest_optuna": "random_forest_trials.csv",
    "xgboost_optuna": "xgboost_trials.csv",
}
REQUIRED_COMPARISON = ("model", "cv_macro_f1", "cv_macro_f1_std", "cv_balanced_accuracy",
                       "cv_rare_recall", "cv_rare_precision", "elapsed_seconds",
                       "completed_trials", "best_params")
REQUIRED_FOLDS = ("model", "fold", "macro_f1")
REQUIRED_TRIALS = ("number", "value", "state")
REQUIRED_ENV = ("python", "sklearn", "optuna", "xgboost", "seed", "folds", "trials_requested", "scope")
ENV_ROWS = (("Python", "python"), ("scikit-learn", "sklearn"), ("Optuna", "optuna"),
            ("XGBoost", "xgboost"), ("NumPy", "numpy"), ("pandas", "pandas"),
            ("Random seed", "seed"), ("Training rows", "train_rows"), ("CV folds", "folds"),
            ("Trials requested per study", "trials_requested"),
            ("Time limit per study (s)", "timeout_seconds_per_study"),
            ("Estimator jobs", "estimator_jobs"))


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def model_label(name: str) -> str:
    return MODEL_LABELS.get(str(name), str(name))


def _read_csv(path: Path, required) -> pd.DataFrame:
    if not path.is_file():
        raise ValueError(f"missing file {path.name}")
    df = pd.read_csv(path)
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise ValueError(f"{path.name} lacks the columns: " + ", ".join(missing))
    if df.empty:
        raise ValueError(f"{path.name} is empty")
    return df


def load_optimization_results(opt_dir) -> dict:
    """Read and validate the study files. Raises ValueError with a readable message."""
    opt_dir = Path(opt_dir)
    comparison = _read_csv(opt_dir / "comparison.csv", REQUIRED_COMPARISON)
    folds = _read_csv(opt_dir / "best_fold_scores.csv", REQUIRED_FOLDS)
    env_path = opt_dir / "environment.json"
    if not env_path.is_file():
        raise ValueError("missing file environment.json")
    env = json.loads(env_path.read_text(encoding="utf-8"))
    if not isinstance(env, dict):
        raise ValueError("environment.json must contain an object")
    absent = [k for k in REQUIRED_ENV if k not in env]
    if absent:
        raise ValueError("environment.json lacks: " + ", ".join(absent))
    trials = {model: _read_csv(opt_dir / name, REQUIRED_TRIALS) for model, name in TRIAL_FILES.items()}
    return {"comparison": comparison, "folds": folds, "env": env, "trials": trials}


def convergence_frame(trials: pd.DataFrame) -> pd.DataFrame:
    """Completed trials with the best score found so far (the study maximises macro-F1)."""
    done = trials[trials["state"].astype(str).str.upper() == "COMPLETE"].copy()
    done["value"] = pd.to_numeric(done["value"], errors="coerce")
    done = done.dropna(subset=["value"]).sort_values("number")
    done["best_so_far"] = done["value"].cummax()
    return done.loc[:, ["number", "value", "best_so_far"]].reset_index(drop=True)


def format_params(value) -> str:
    """Compact text for a best_params cell (JSON text, dict or empty)."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return value
    if isinstance(value, dict):
        return ", ".join(f"{k}={v}" for k, v in sorted(value.items()))
    return str(value)


def reference_score(comparison: pd.DataFrame):
    rows = comparison[comparison["model"] == REFERENCE_MODEL]
    return None if rows.empty else float(rows["cv_macro_f1"].iloc[0])


def comparison_table(comparison: pd.DataFrame) -> pd.DataFrame:
    """Readable comparison table (one row per model)."""
    ref = reference_score(comparison)
    rows = []
    for r in comparison.itertuples(index=False):
        row = {
            "Model": model_label(r.model),
            "CV macro-F1 (mean)": float(r.cv_macro_f1),
            "CV macro-F1 (std)": float(r.cv_macro_f1_std),
            "CV balanced accuracy": float(r.cv_balanced_accuracy),
            "Rare-class recall (CV)": float(r.cv_rare_recall),
            "Rare-class precision (CV)": float(r.cv_rare_precision),
            "Completed trials": int(r.completed_trials),
            "Search time (s)": float(r.elapsed_seconds),
        }
        if ref is not None:
            row["Difference vs reference"] = float(r.cv_macro_f1) - ref
        row["Best parameters"] = format_params(r.best_params)
        rows.append(row)
    return pd.DataFrame(rows)


def environment_table(env: dict) -> pd.DataFrame:
    rows = [(label, str(env[key])) for label, key in ENV_ROWS if key in env]
    return pd.DataFrame(rows, columns=["Setting", "Value"])


# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------

def _finish(fig, height: int):
    fig.update_layout(height=height)
    try:
        import visualization  # noqa: F401  (registers the shared Plotly template)
        fig.update_layout(template="fw_dark")
    except Exception:
        pass  # keep Plotly's default look
    return fig


def convergence_chart(trials: dict, reference: float | None):
    fig = go.Figure()
    for model, frame in trials.items():
        conv = convergence_frame(frame)
        fig.add_scatter(x=conv["number"], y=conv["best_so_far"], mode="lines+markers",
                        name=model_label(model))
    if reference is not None:
        fig.add_hline(y=reference, line_dash="dash", annotation_text="Decision Tree reference")
    fig.update_layout(title="Best CV macro-F1 found so far", xaxis_title="Trial number",
                      yaxis_title="Best CV macro-F1")
    return _finish(fig, 400)


def fold_chart(folds: pd.DataFrame):
    fig = go.Figure()
    for model, part in folds.groupby("model", sort=False):
        part = part.sort_values("fold")
        fig.add_bar(x=part["fold"].astype(str), y=part["macro_f1"], name=model_label(model))
    fig.update_layout(barmode="group", title="Macro-F1 of the best configuration on each fold",
                      xaxis_title="Validation fold", yaxis_title="Macro-F1")
    return _finish(fig, 400)


# ---------------------------------------------------------------------------
# Streamlit rendering
# ---------------------------------------------------------------------------

def render_optimization_dashboard(opt_dir) -> None:
    st.subheader("Optuna and XGBoost comparison")
    opt_dir = Path(opt_dir)
    if not opt_dir.is_dir():
        st.info("No Optuna/XGBoost study results were found (reports/optuna). "
                "The deployed model does not depend on this experiment.")
        return
    try:
        data = load_optimization_results(opt_dir)
    except (OSError, ValueError) as exc:
        st.warning("The optimization results are incomplete or unreadable. "
                   "The other results are not affected.")
        st.caption(f"Reason: {str(exc)[:200]}")
        return
    try:
        _render(data)
    except Exception as exc:
        st.warning("The optimization dashboard could not be displayed. "
                   "The other results are not affected.")
        st.caption(f"Reason: {str(exc)[:200]}")


def _render(data: dict) -> None:
    comparison, folds, env, trials = data["comparison"], data["folds"], data["env"], data["trials"]
    ref = reference_score(comparison)
    st.warning("Exploratory result. These are best cross-validation scores from a small, "
               "time-boxed search on the training split. They are selection-biased and are not "
               "independent generalization estimates, and the deployed model was not changed.")

    cards = st.columns(len(comparison))
    for box, row in zip(cards, comparison.itertuples(index=False)):
        delta = None
        if ref is not None and row.model != REFERENCE_MODEL:
            delta = f"{float(row.cv_macro_f1) - ref:+.4f} vs reference"
        box.metric(model_label(row.model), f"{float(row.cv_macro_f1):.4f}", delta=delta,
                   delta_color="off", help="Mean macro-F1 over the validation folds.")
    st.caption("Mean cross-validated macro-F1 on the same grouped folds. A difference here "
               "does not show that a model would generalize better.")

    st.dataframe(comparison_table(comparison).round(4), hide_index=True)
    st.plotly_chart(convergence_chart(trials, ref), key="opt_convergence")
    st.plotly_chart(fold_chart(folds), key="opt_folds")

    requested = env.get("trials_requested")
    done = ", ".join(f"{model_label(r.model)}: {int(r.completed_trials)}"
                     for r in comparison.itertuples(index=False) if r.model != REFERENCE_MODEL)
    st.caption(f"Completed trials ({requested} requested per study): {done}. "
               "The rare class (reset-both) has very few examples per fold, so its "
               "recall and precision are highly uncertain.")
    with st.expander("Search environment"):
        st.dataframe(environment_table(env), hide_index=True)
        st.caption(str(env["scope"]))

def verify_experiment_artifacts(opt_dir, root):

    opt_dir = Path(opt_dir)
    root = Path(root)

    environment = json.loads(
        (opt_dir / "environment.json").read_text(
            encoding="utf-8"
        )
    )

    hashes = environment["hashes"]

    required = (
        "data/processed/train.csv",
        "models/metadata.json",
        "models/firewall_pipeline.joblib",
    )

    for relative_path in required:

        expected = hashes.get(relative_path)
        path = root / relative_path

        if expected is None or not path.is_file():
            return False

        actual = hashlib.sha256(
            path.read_bytes()
        ).hexdigest()

        if actual != expected:
            return False

    return True
