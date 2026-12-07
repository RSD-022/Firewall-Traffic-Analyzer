"""
Validate SHAP explanations on real firewall records.

Run from the repository root:
    python -m src.validate_explainability
"""

import json
import sys
from pathlib import Path

import joblib
import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import shap
import sklearn

from src.explainability import (
    build_explainer,
    explain_prediction,
    waterfall_figure,
    force_plot_figure,
    fallback_table,
    global_importance,
    additivity_report,
    model_fingerprint,
)

ROOT = Path(__file__).resolve().parents[1]

MODEL_PATH = ROOT / "models/firewall_pipeline.joblib"
META_PATH = ROOT / "models/metadata.json"
DATA_PATH = ROOT / "data/processed/test.csv"

OUTPUT = ROOT / "reports/explainability"
FIGURES = OUTPUT / "figures"

SEED = 42
TOLERANCE = 1e-6


def main():

    OUTPUT.mkdir(parents=True, exist_ok=True)
    FIGURES.mkdir(parents=True, exist_ok=True)

    print("=" * 65)
    print("SHAP VALIDATION - FIREWALL TRAFFIC ANALYZER")
    print("=" * 65)

    # 1. Load the existing trained model
    pipeline = joblib.load(MODEL_PATH)

    metadata = json.loads(
        META_PATH.read_text(encoding="utf-8")
    )

    features = metadata["feature_columns"]
    classes = metadata["class_labels"]

    # 2. Load real held-out firewall records
    df = pd.read_csv(DATA_PATH)

    X = df[features].copy()
    y = df["Action"].str.strip().str.lower()

    predictions = pipeline.predict(X)

    print("Model:", metadata["model_name"])
    print("Test records:", len(X))
    print("Input features:", len(features))
    print("Classes:", classes)

    # 3. Build the SHAP explanation engine
    bundle = build_explainer(pipeline, features)

    assert list(bundle.class_labels) == classes

    print("SHAP explainer created successfully.")
    print("Encoded features:", len(bundle.encoded_names))

    # 4. Create a class-aware validation sample
    # Include all available rare-class observations,
    # up to 100 records from each observed class.

    sample_parts = []

    for label in classes:

        subset = X.loc[y == label]

        if not subset.empty:
            sample_parts.append(
                subset.sample(
                    n=min(100, len(subset)),
                    random_state=SEED,
                )
            )

    validation_sample = pd.concat(sample_parts)

    # 5. Verify SHAP additivity for every output class

    print("\n--- ADDITIVITY VALIDATION ---")

    report = additivity_report(
        bundle,
        validation_sample,
        max_rows=len(validation_sample),
        random_state=SEED,
    )

    print(report.to_string(index=False))

    report.to_csv(
        OUTPUT / "additivity_report.csv",
        index=False,
    )

    max_error = float(report["max_abs_error"].max())

    assert np.isfinite(max_error)
    assert max_error <= TOLERANCE, (
        f"SHAP additivity validation failed: {max_error}"
    )

    print("Additivity validation: PASSED")

    # 6. Generate local explanations
    # Prefer correctly classified examples when available.

    cases = []

    for label in classes:

        predicted_indices = np.flatnonzero(
            predictions == label
        )

        if len(predicted_indices) == 0:
            print("No predicted example for:", label)
            continue

        correct_indices = np.flatnonzero(
            (predictions == label)
            & (y.to_numpy() == label)
        )

        candidates = (
            correct_indices
            if len(correct_indices) > 0
            else predicted_indices
        )

        cases.append(
            (label, int(candidates[0]))
        )

    # Add a rare-class misclassification example.

    rare_errors = np.flatnonzero(
        (y.to_numpy() == "reset-both")
        & (predictions != "reset-both")
    )

    if len(rare_errors) > 0:
        cases.append(
            ("reset_both_misclassified", int(rare_errors[0]))
        )

    summaries = []

    for case_name, index in cases:

        record = X.iloc[[index]]

        explanation = explain_prediction(
            bundle,
            record,
        )

        assert explanation.additivity_error <= TOLERANCE

        assert explanation.predicted_class == str(
            predictions[index]
        )

        print("\n---", case_name.upper(), "---")
        print("Actual action:", y.iloc[index])
        print("Predicted action:", explanation.predicted_class)
        print("Base value:", explanation.base_value)
        print("Model score:", explanation.model_score)
        print("Reconstructed:", explanation.reconstructed_score)
        print("Additivity error:", explanation.additivity_error)

        # Waterfall plot
        plt.close("all")

        fig = waterfall_figure(explanation)

        fig.savefig(
            FIGURES / f"waterfall_{case_name}.png",
            dpi=200,
            bbox_inches="tight",
        )

        plt.close("all")

        # Force plot
        fig = force_plot_figure(explanation)

        fig.savefig(
            FIGURES / f"force_{case_name}.png",
            dpi=200,
            bbox_inches="tight",
        )

        plt.close("all")

        # Export feature contributions
        table = fallback_table(
            explanation,
            top_n=len(features),
        )

        table.to_csv(
            OUTPUT / f"contributions_{case_name}.csv",
            index=False,
        )

        summaries.append({
            "case": case_name,
            "test_row_position": index,
            "actual_action": str(y.iloc[index]),
            "predicted_action": explanation.predicted_class,
            "explained_class": explanation.explained_class,
            "base_value": explanation.base_value,
            "model_score": explanation.model_score,
            "reconstructed_score": (
                explanation.reconstructed_score
            ),
            "additivity_error": explanation.additivity_error,
        })

    pd.DataFrame(summaries).to_csv(
        OUTPUT / "local_explanations.csv",
        index=False,
    )

    # 7. Global feature importance
    # Use a reproducible random sample of test records.

    print("\n--- GLOBAL SHAP IMPORTANCE ---")

    importance = global_importance(
        bundle,
        X,
        max_rows=500,
        random_state=SEED,
    )

    print(importance.to_string(index=False))

    importance.to_csv(
        OUTPUT / "global_importance.csv",
        index=False,
    )

    ordered = importance.sort_values(
        "mean_abs_contribution",
        ascending=True,
    )

    fig, ax = plt.subplots(figsize=(10, 6))

    ax.barh(
        ordered["feature"],
        ordered["mean_abs_contribution"],
        color="#2563eb",
    )

    ax.set_xlabel("Mean absolute aggregated SHAP contribution")
    ax.set_title("Global SHAP Importance - Predicted Classes")
    ax.grid(axis="x", alpha=0.25)

    fig.tight_layout()

    fig.savefig(
        FIGURES / "global_importance.png",
        dpi=200,
        bbox_inches="tight",
    )

    plt.close(fig)

    # 8. Save reproducibility information

    validation_metadata = {
        "model": metadata["model_name"],
        "model_sha256": model_fingerprint(MODEL_PATH),
        "dataset_sha256": model_fingerprint(DATA_PATH),
        "test_rows": len(X),
        "validation_rows": len(validation_sample),
        "validation_class_counts": {
            label: int(
                (y.loc[validation_sample.index] == label).sum()
            )
            for label in classes
        },
        "global_sample_rows": int(
            importance["rows_explained"].iloc[0]
        ),
        "random_seed": SEED,
        "tolerance": TOLERANCE,
        "maximum_additivity_error": max_error,
        "python": sys.version,
        "shap": shap.__version__,
        "numpy": np.__version__,
        "pandas": pd.__version__,
        "sklearn": sklearn.__version__,
        "output_scale": "probability",
        "validation_passed": True,
        "scope": (
            "Descriptive explanations of a fixed model on "
            "historical firewall flow records. No training "
            "or hyperparameter selection."
        ),
        "limitations": (
            "Aggregated encoded-feature contributions are "
            "not causal explanations. Model scores are not "
            "calibrated probabilities of correctness."
        ),
    }

    (OUTPUT / "validation_metadata.json").write_text(
        json.dumps(validation_metadata, indent=2),
        encoding="utf-8",
    )

    print("\n" + "=" * 65)
    print("SHAP VALIDATION COMPLETED SUCCESSFULLY")
    print("Maximum additivity error:", max_error)
    print("Results saved to:", OUTPUT)
    print("=" * 65)


if __name__ == "__main__":
    main()