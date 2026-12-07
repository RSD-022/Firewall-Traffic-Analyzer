"""Streamlit integration for the SHAP explanation engine."""

from pathlib import Path
from threading import RLock

import matplotlib.pyplot as plt
import streamlit as st

from explainability import (
    build_explainer,
    explain_prediction,
    waterfall_figure,
    force_plot_figure,
    fallback_table,
    model_fingerprint,
    EXPLANATION_DISCLAIMER,
    RARE_CLASS_NOTE,
)

_PLOT_LOCK = RLock()


@st.cache_resource(show_spinner=False)
def cached_explainer(
    fingerprint,
    features,
    _pipeline,
):
    return build_explainer(_pipeline, features)


def render_explanation(
    model,
    record,
    features,
    model_path,
):
    st.subheader("Explainable AI — SHAP")

    try:
        with st.spinner("Computing explanation..."):

            fingerprint = model_fingerprint(
                Path(model_path)
            )

            bundle = cached_explainer(
                fingerprint,
                tuple(features),
                model,
            )

            explanation = explain_prediction(
                bundle,
                record,
            )

        c1, c2, c3 = st.columns(3)

        c1.metric(
            "Explained action",
            explanation.explained_class.upper(),
        )

        c2.metric(
            "Model score",
            f"{explanation.model_score:.2%}",
        )

        c3.metric(
            "Reconstruction error",
            f"{explanation.additivity_error:.2e}",
        )

        tab1, tab2, tab3 = st.tabs([
            "Waterfall plot",
            "Force plot",
            "Feature contributions",
        ])

        with tab1:
            try:
                with _PLOT_LOCK:
                    fig = waterfall_figure(explanation)
                    try:
                        st.pyplot(fig)
                    finally:
                        plt.close(fig)
            except Exception:
                st.warning("Waterfall plot unavailable.")
                st.dataframe(
                    fallback_table(explanation),
                    hide_index=True,
                )

        with tab2:
            try:
                with _PLOT_LOCK:
                    fig = force_plot_figure(explanation)
                    try:
                        st.pyplot(fig)
                    finally:
                        plt.close(fig)
            except Exception:
                st.warning("Force plot unavailable.")
                st.dataframe(
                    fallback_table(explanation),
                    hide_index=True,
                )

        with tab3:
            st.dataframe(
                fallback_table(
                    explanation,
                    top_n=len(features),
                ),
                hide_index=True,
            )

        st.caption(
            "Positive contributions increase the "
            "explained class score; negative "
            "contributions decrease it."
        )

        st.info(EXPLANATION_DISCLAIMER)
        st.warning(RARE_CLASS_NOTE)

    except Exception:
        st.warning(
            "SHAP explanation is unavailable. "
            "The firewall prediction remains valid "
            "as a model output."
        )