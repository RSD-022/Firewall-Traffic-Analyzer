"""Extra SHAP views for the Streamlit app.

- Global SHAP importance (opt-in, computed on a seeded sample of the held-out test rows).
- SHAP explanation of ONE selected record of a batch prediction (opt-in, kept in session_state).

The helpers without Streamlit calls are pure and unit-tested. The SHAP engine itself
(src/explainability.py) and render_explanation (src/ui_explainability.py) are reused unchanged.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

GLOBAL_SAMPLE_ROWS = 500
GLOBAL_SAMPLE_SEED = 42
BATCH_STATE_KEY = "batch_expl"
BATCH_WIDGET_KEYS = ("batch_expl_row", "batch_expl_on")


# ---------------------------------------------------------------------------
# Pure helpers (no Streamlit calls)
# ---------------------------------------------------------------------------

def upload_digest(content: bytes) -> str:
    """Fingerprint of an uploaded file, used to detect a new upload."""
    return hashlib.sha256(content).hexdigest()


def importance_table(raw: pd.DataFrame) -> pd.DataFrame:
    """Readable, sorted table from explainability.global_importance()."""
    needed = {"feature", "mean_abs_contribution", "mean_signed_contribution", "rows_explained"}
    missing = needed - set(raw.columns)
    if missing:
        raise ValueError("Unexpected importance table, missing: " + ", ".join(sorted(missing)))
    table = raw.loc[:, ["feature", "mean_abs_contribution", "mean_signed_contribution"]].copy()
    table = table.sort_values("mean_abs_contribution", ascending=False).reset_index(drop=True)
    table.columns = ["Feature", "Mean |contribution|", "Mean signed contribution"]
    return table


def compute_global_importance(bundle, test_path, features, max_rows=GLOBAL_SAMPLE_ROWS,
                              seed=GLOBAL_SAMPLE_SEED) -> pd.DataFrame:
    """Global SHAP importance on a seeded sample of the held-out test file."""
    from explainability import global_importance

    X = pd.read_csv(test_path, usecols=list(features))
    return global_importance(bundle, X, max_rows=max_rows, random_state=seed)


def make_batch_state(upload_id: str, model_fp: str, features, df: pd.DataFrame,
                     output: pd.DataFrame) -> dict:
    """What must be remembered after a successful batch prediction."""
    state = {
        "upload": upload_id,
        "model": model_fp,
        "features": tuple(features),
        "X": df.loc[:, list(features)].reset_index(drop=True).copy(),
        "output": output.reset_index(drop=True).copy(),
        "observed": None,
    }
    if "Action" in df.columns:
        state["observed"] = df["Action"].astype(str).reset_index(drop=True).copy()
    return state


def batch_state_is_current(state, upload_id: str, model_fp: str, features) -> bool:
    """True only if the stored prediction belongs to this upload, model and feature schema."""
    return (isinstance(state, dict)
            and state.get("upload") == upload_id
            and state.get("model") == model_fp
            and state.get("features") == tuple(features))


def clear_batch_state(session) -> None:
    """Forget the stored batch prediction and its widget values."""
    session.pop(BATCH_STATE_KEY, None)
    for key in BATCH_WIDGET_KEYS:
        session.pop(key, None)


def row_summary(state: dict, row_number: int) -> pd.DataFrame:
    """One-row table: predicted action, score and (if uploaded) the observed label."""
    n = len(state["X"])
    if not 1 <= row_number <= n:
        raise ValueError(f"Row number must be between 1 and {n}.")
    i = row_number - 1
    output = state["output"]
    data = {"Row": row_number, "Predicted action": output["Predicted Action"].iloc[i]}
    score_columns = [c for c in output.columns if "score" in str(c).lower()]
    if score_columns:
        data[score_columns[0]] = output[score_columns[0]].iloc[i]
    if state.get("observed") is not None:
        data["Observed label (uploaded)"] = state["observed"].iloc[i]
    return pd.DataFrame([data])


def record_for_row(state: dict, row_number: int) -> pd.DataFrame:
    """The validated feature row (a one-row DataFrame) that the model received."""
    n = len(state["X"])
    if not 1 <= row_number <= n:
        raise ValueError(f"Row number must be between 1 and {n}.")
    return state["X"].iloc[[row_number - 1]].copy()


# ---------------------------------------------------------------------------
# Global SHAP importance (Model Performance page)
# ---------------------------------------------------------------------------

@st.cache_data(show_spinner=False)
def _cached_global_importance(fingerprint: str, features: tuple, test_path: str,
                              test_mtime: float, max_rows: int, seed: int, _model) -> pd.DataFrame:
    from ui_explainability import cached_explainer

    bundle = cached_explainer(fingerprint, features, _model)
    return compute_global_importance(bundle, test_path, list(features), max_rows, seed)


def render_global_importance(model, model_path, features, test_path) -> None:
    st.subheader("Global SHAP importance")
    st.caption(
        "Mean absolute aggregated SHAP contribution of each input field over a seeded sample "
        "of held-out test rows, measured on each row's predicted class. It describes how this "
        "model computes its scores. It is not causal importance and not specific to one class. "
        "Related fields (Bytes with Bytes Sent/Received, Packets with pkts_sent/pkts_received) "
        "share credit, so read them together.")
    test_path = Path(test_path)
    if model is None or not Path(model_path).is_file():
        st.info("No trained pipeline found, so global SHAP importance is unavailable.")
        return
    if not test_path.is_file():
        st.info(f"Test file not found ({test_path.name}); global SHAP importance is unavailable.")
        return
    if st.button("Compute global SHAP importance", key="gs_compute"):
        st.session_state["gs_requested"] = True
    if not st.session_state.get("gs_requested"):
        st.caption("Opt-in: press the button to compute it (a few seconds).")
        return
    try:
        from explainability import model_fingerprint

        with st.spinner("Computing global SHAP importance..."):
            raw = _cached_global_importance(
                model_fingerprint(Path(model_path)), tuple(features), str(test_path),
                test_path.stat().st_mtime, GLOBAL_SAMPLE_ROWS, GLOBAL_SAMPLE_SEED, model)
        table = importance_table(raw)
        rows = int(raw["rows_explained"].iloc[0])

        ordered = table.iloc[::-1]
        fig = go.Figure(go.Bar(
            x=ordered["Mean |contribution|"], y=ordered["Feature"], orientation="h",
            marker_color="#22D3EE", marker_line=dict(width=0)))
        fig.update_layout(
            title="Global SHAP importance (predicted-class output)",
            xaxis_title="Mean absolute aggregated contribution (class-score scale)",
            yaxis_title="Feature", height=max(320, 32 * len(table) + 120))
        try:
            import visualization  # noqa: F401  (registers the shared Plotly template)
            fig.update_layout(template="fw_dark")
        except Exception:
            pass  # keep Plotly's default look if the shared template is unavailable
        st.plotly_chart(fig, key="gs_chart")
        st.dataframe(table.round(6), hide_index=True)
        st.caption(f"Computed on {rows:,} rows sampled with seed {GLOBAL_SAMPLE_SEED} from "
                   f"{test_path.name}. Aggregated encoded-feature contributions, not exact "
                   "Shapley values over the original fields.")
    except Exception as exc:  # the rest of the page must stay usable
        st.warning("Global SHAP importance is unavailable. The other results are not affected.")
        st.caption(f"Reason: {str(exc)[:200]}")


# ---------------------------------------------------------------------------
# SHAP for one selected batch record (Batch Prediction page)
# ---------------------------------------------------------------------------

def remember_batch_prediction(upload_id: str, df: pd.DataFrame, output: pd.DataFrame,
                              model_path, features) -> None:
    """Call right after a successful batch prediction."""
    from explainability import model_fingerprint

    fingerprint = model_fingerprint(Path(model_path))
    if not batch_state_is_current(st.session_state.get(BATCH_STATE_KEY), upload_id,
                                  fingerprint, features):
        clear_batch_state(st.session_state)  # new upload or model: start fresh
    st.session_state[BATCH_STATE_KEY] = make_batch_state(upload_id, fingerprint, features, df, output)


def render_batch_explanation(model, model_path, features, upload_id: str) -> None:
    state = st.session_state.get(BATCH_STATE_KEY)
    if state is None:
        return
    try:
        from explainability import model_fingerprint

        fingerprint = model_fingerprint(Path(model_path))
        if not batch_state_is_current(state, upload_id, fingerprint, features):
            clear_batch_state(st.session_state)  # never show an explanation for another file
            return
        st.subheader("Explain one record (optional)")
        st.caption("SHAP is computed for one selected row at a time, never for the whole file. "
                   "The score is an uncalibrated model score, and the observed label (if the "
                   "CSV had one) is shown separately from the prediction.")
        row = st.number_input("Row number (1 = first data row)", min_value=1,
                              max_value=len(state["X"]), step=1, key=BATCH_WIDGET_KEYS[0])
        row = int(row)
        st.dataframe(row_summary(state, row), hide_index=True)
        if st.toggle("Explain this row with SHAP", key=BATCH_WIDGET_KEYS[1]):
            from ui_explainability import render_explanation

            render_explanation(model, record_for_row(state, row), features, model_path)
    except Exception as exc:
        st.warning("The record explanation is unavailable. The predictions above are not affected.")
        st.caption(f"Reason: {str(exc)[:200]}")
