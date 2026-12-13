# Intelligent Firewall Traffic Analyzer

Data Mining mini-project (EMP, 2026/2027) — supervised classification of firewall log records into the action taken by the firewall: `allow`, `deny`, `drop` or `reset-both`.

**Contents:** [1. Context, objectives and dataset](#1-context-objectives-and-dataset) · [2. Installation and local execution](#2-installation-and-local-execution) · [3. Team roles and contribution matrix](#3-team-roles-and-contribution-matrix) · [4. Key results](#4-key-results) · [Repository structure](#repository-structure) · [Documentation](#documentation)

---

## 1. Context, objectives and dataset

### Problem statement

Modern firewalls generate large amounts of traffic logs that are hard to analyse by hand. This project uses data mining and supervised machine learning to learn, from historical logs, which action the firewall applied to a network flow, and to predict it for new flows:

`Network flow features  →  Machine learning model  →  Firewall action`

### Objectives

1. Clean and explore the data, and test statistical hypotheses about the relation between traffic features and the firewall action.
2. Train, tune and compare the six classifiers of the course (Zero-R, KNN, Decision Tree, Random Forest, Naive Bayes, SVM) with a leakage-free protocol.
3. Deploy the selected model in an interactive Streamlit application (traffic analytics, single-flow and batch prediction, model performance, SHAP explanations).
4. Explain the deployed model with SHAP, test optimised alternatives (Optuna/XGBoost), and verify the result with automated tests and CI.

### Scope and system behaviour

This project is a **predictive and analytical model, not an active enforcement agent**. It does not sit inline on the network path or block connections in real time. It predicts the historical action associated with a flow, which is useful for:

1. **Policy auditing:** a flow predicted as `deny`/`drop` but logged as `allow` points to a possible gap or conflict in the rule base.
2. **Offline log intelligence:** bulk historical logs can be scored to surface traffic that resembles blocked signatures.
3. **Decision support:** an analytical assistant that helps analysts understand past decisions on ambiguous traffic.

### Dataset

| Item | Value |
|---|---|
| Name and source | Internet Firewall Data — [UCI Machine Learning Repository #542](https://archive.ics.uci.edu/dataset/542/internet+firewall+data) |
| Size | 65,532 records × 12 columns (11 features + target), no missing values; `data/raw/log2.csv` (2.9 MB) is included in the repository |
| Features | Source Port, Destination Port, NAT Source Port, NAT Destination Port, Bytes, Bytes Sent, Bytes Received, Packets, Elapsed Time (sec), pkts_sent, pkts_received |
| Target | `Action` — allow (57.4 %), deny (22.9 %), drop (19.6 %), reset-both (0.08 %, 54 records) |
| After cleaning | 8,362 exact duplicates removed → 57,170 unique records; group-aware 80/20 split: 45,736 train / 11,434 test |

Ports are treated as **categorical identifiers** (one-hot encoded, ports seen fewer than 50 times grouped as "infrequent"), not as quantities. Byte, packet and time features are heavily right-skewed and are transformed with `log1p` followed by standardisation.

---

## 2. Installation and local execution

**Requirements:** Python 3.11 or newer, Git. Tested on Linux with Python 3.14 and scikit-learn 1.9.1.

```bash
# 1. Clone the repository
git clone https://github.com/RSD-022/Firewall-Traffic-Analyzer.git
cd Firewall-Traffic-Analyzer

# 2. Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

# 3a. Application only (dashboard, SHAP explanations and benchmarks)
pip install -r requirements-app.txt

# 3b. Notebooks, tests and SHAP validation
pip install -r requirements.txt

# 3c. Optional: replay the Optuna/XGBoost study (includes requirements.txt)
pip install -r requirements-optuna.txt

# 4. Launch the application (opens http://localhost:8501)
streamlit run src/app.py

# 5. Run the automated tests (156 tests)
pytest -q
```

The dataset, the trained pipeline (`models/firewall_pipeline.joblib`), its metrics and the saved SHAP, Optuna and benchmark reports are included, so the application works immediately after installation; no download or re-run is needed.

**Continuous integration.** Two GitHub Actions workflows protect the repository. *Firewall Project - Automated Tests* runs on every push or pull request to `main`: it installs `requirements.txt`, checks dependencies with `pip check` and runs the full pytest suite (156 tests) on Python 3.14. *Optuna and XGBoost Smoke Test* runs on pull requests that modify the optimisation script, the preprocessing module or the requirements files (and on manual dispatch): it installs `requirements-optuna.txt`, runs a one-trial study with a 120-second timeout and verifies that the tracked model, data and `reports/optuna/` artifacts are unchanged. The tests workflow is green on the latest `main` commit (`16c9073`), and the Optuna smoke test is green on the final feature branch.

**Reproducing the results.** Run the notebooks in order from the repository root:

| Notebook | Purpose | Main outputs |
|---|---|---|
| `01_eda_and_cleaning` | Data quality audit, EDA, statistical tests | cleaned data, EDA figures |
| `02_preprocessing_encoding` | Deduplication, group-aware train/test split, encoding design | `data/processed/train.csv`, `test.csv` |
| `03_model_training_evaluation` | First benchmark, feature ablations, leakage audits | `reports/*.csv` |
| `04_ml_improvement_experiments` | Rare-class experiments (class weights, thresholds, importance) | `reports/*.csv` |
| `05_full_tuning_benchmark` | GridSearchCV on all six models, ROC/PR curves, significance tests (≈ 20–30 min) | `reports/tuning/`, `docs/latex/figures/ch05/` |
| `06_final_model_export` | Final model selection and export for the application | `models/` (pipeline, `metadata.json`, `metrics.json`), decision-tree rules |
| `07_statistical_tests` | Assumption checks, Kruskal–Wallis on all features, Dunn post-hoc, χ², Spearman | `reports/*tests*.csv`, `docs/latex/figures/ch03/` |
| `08_performance_benchmark` | Latency, throughput and memory of the deployed pipeline (no training) | `reports/performance/`, `reports/performance/figures/` |
| `09_optuna_xgboost_evaluation` | Analysis of the saved Optuna/XGBoost studies (no training) | `reports/optuna/`, `reports/optuna/figures/` |

Detailed usage of each application page: [README_APP_SETUP_USAGE.md](README_APP_SETUP_USAGE.md).

---

## 3. Team roles and contribution matrix

Members are identified by their student codes only.

| Code | Role | Main responsibilities |
|---|---|---|
| **RSD-022** | Team leader — data preparation, EDA and statistics | Coordination, data cleaning, EDA, statistical tests, preprocessing pipeline, final tuning benchmark and model export |
| **RSD-020** | Machine learning | Model training and evaluation, first benchmark, ablations and rare-class experiments |
| **RSD-009** | Streamlit application | Dashboard architecture, visualisations, prediction pages, model integration, automated tests |
| **RSD-002** | Documentation | README, application guide, report |

**Contribution matrix** (● main author, ○ contributor):

| Deliverable | RSD-022 | RSD-020 | RSD-009 | RSD-002 |
|---|:-:|:-:|:-:|:-:|
| Data cleaning, EDA and statistical tests (`notebooks/01`, `07`, `src/statistical_tests.py`) | ● | ○ | ○ | |
| Preprocessing and split (`notebooks/02`, `src/preprocessing.py`) | ● | ○ | | |
| Model benchmark and ablations (`notebooks/03`, `04`, `src/models.py`) | ○ | ● | | |
| Full tuning and final model (`notebooks/05`, `06`, `models/`) | ● | | | |
| Streamlit application (`src/app.py`, `visualization.py`, `theme.py`, `inference.py`) | | ○ | ● | |
| Explainable AI (`src/explainability.py`, `validate_explainability.py`, `ui_explainability.py`, `ui_shap_extras.py`) | ○ | ○ | ● | |
| Optuna/XGBoost study (`src/optuna_experiments.py`, `notebooks/09`) | ○ | ● | | |
| Computational benchmark (`src/benchmarking.py`, `notebooks/08`, `ui_performance.py`) | ○ | ● | ● | |
| CI workflows (`.github/workflows/`) | ● | ○ | ○ | |
| Automated tests (`tests/`) | ○ | ○ | ● | |
| Documentation (`README*.md`) | ○ | | ○ | ● |
| Report (`docs/latex/`, `docs/Rapport_MiniProject.pdf`) | ● | ○ | ○ | ● |

The full per-member history is visible with `git shortlog -sn --no-merges` and in the merged pull requests.

---

## 4. Key results


### Evaluation protocol

- **Group-aware cross-validation:** `StratifiedGroupKFold(n_splits=5)` on the training set, where the group is a hash of the 11 features, so identical feature vectors never appear in both the training and validation folds.

- **Selection metric: macro-F1.** Accuracy is misleading on this imbalanced dataset. Predicting `allow` for every record yields approximately 65.49% accuracy on the cleaned test set, but only 19.79% macro-F1, because Zero-R fails to identify the other three classes. Macro-F1 gives the rare `reset-both` class the same importance as `allow`.

- **Hyperparameter optimisation:** `GridSearchCV` evaluates the five classifiers with tunable hyperparameters using group-aware cross-validation. The Zero-R baseline uses a fixed `most_frequent` strategy and is not tuned. Preprocessing is fitted independently within each training fold to prevent validation leakage. The held-out test set is reserved for final evaluation after model selection.


### Model comparison

CV = mean ± standard deviation of macro-F1 over the 5 folds; test = held-out set (11,434 flows, 11 `reset-both`).

| Model | Best hyperparameters (GridSearchCV) | CV macro-F1 | Test macro-F1 | Test ROC-AUC (OvR) | Reset-both recall | ms / 1,000 flows |
|---|---|---|---|---|---|---|
| **Decision Tree (selected)** | gini, max_depth = 20, min_samples_leaf = 1, ccp_alpha = 0 | 0.8478 ± 0.038 | **0.790** | **0.998** | 1 / 11 | **2.15** |
| Random Forest | 200 trees, max_features = 0.5, min_samples_leaf = 2 | 0.8479 ± 0.038 | 0.790 | 0.998 | 1 / 11 | 13.79 |
| KNN | k = 5, Manhattan distance, distance weighting | 0.8478 ± 0.038 | 0.790 | 0.931 | 1 / 11 | 282.33 |
| SVM (SVC)¹ | RBF kernel, C = 10, γ = scale | 0.8417 ± 0.052 | 0.790 | 0.996 | 1 / 11 | 10.14 |
| Gaussian Naive Bayes | var_smoothing = 1e-5 | 0.7076 ± 0.006 | 0.710 | 0.993 | **11 / 11** | 3.14 |
| Zero-R (baseline) | majority class (`most_frequent`), fixed | 0.197861 ± 0.000011 | 0.198 | 0.500 | 0 / 11 | 1.59 |

¹ Kernel SVC was tuned on a stratified sample of 12,043 training rows (≤ 4,000 per class, all `reset-both` rows) because its cost grows about quadratically with the number of rows. Kernel study: RBF 0.842 > polynomial 0.836 ≈ linear 0.836.

### Explainability (SHAP)

Predictions are explained with TreeSHAP on the deployed Decision Tree, in probability output scale, so that `base value + Σ contributions = predicted class score`. The identity holds to machine precision: the maximum absolute error over 311 class-aware test records (100 per majority class, all 11 `reset-both`) is **3.3 × 10⁻¹⁶** (`reports/explainability/additivity_report.csv`). Global importance is the mean absolute contribution over a seeded sample of 500 test rows (`reports/explainability/global_importance.csv`):

| Feature | Mean absolute SHAP contribution |
|---|---|
| Elapsed Time (sec) | 0.3205 |
| Destination Port | 0.1285 |
| Packets | 0.0494 |
| NAT Destination Port | 0.0171 |
| Bytes Sent | 0.0155 |
| pkts_received | 0.0015 |
| Bytes, Source Port, NAT Source Port, Bytes Received, pkts_sent | < 0.0004 |

SHAP agrees with permutation importance on the two dominant fields and confirms the tree's decision path. For the misclassified `reset-both` record, the model assigns `deny` a score of 0.846; the signed contributions show that `deny` is driven by the same duration and port pattern as a normal blocking decision. These are **descriptive** explanations of a fixed model, not causal evidence and not a security verdict; the application repeats this warning next to every explanation.

### Advanced optimisation study (Optuna and XGBoost)

A training-only, time-boxed Bayesian search re-optimised a Random Forest and an XGBoost classifier on the same five grouped folds (`reports/optuna/`). The Decision Tree configuration is kept as the reference; **no test-set score is claimed for the tuned alternatives**.

| Model | CV macro-F1 (mean ± std) | Δ vs reference | Trials | Search time |
|---|---|---|---|---|
| Decision Tree (deployed, reference) | 0.84781 ± 0.03785 | — | fixed | — |
| Random Forest (Optuna TPE) | 0.84794 ± 0.03778 | +0.00013 (+0.013 pp) | 15 | 156 s |
| XGBoost (Optuna TPE) | 0.84793 ± 0.03776 | +0.00012 (+0.012 pp) | 15 | 146 s |

The best configurations use 50 trees / depth 10 / `sqrt` features (Random Forest) and 100 trees / depth 8 / learning rate 0.145 / subsample 0.747 (XGBoost). All three models have the same mean rare-class recall (0.261) and rare-class precision (1.0) on the folds. The gains are two orders of magnitude smaller than the fold standard deviation (≈ 0.038), so no improvement in generalisation is established. The search is small, selection-biased, and does not replace the pre-registered selection rule; the deployed model is unchanged.

### Computational performance

The deployed pipeline was benchmarked offline on completed log records (`reports/performance/`); no training, tuning, CSV parsing or browser rendering is timed. Each stage uses 10 warm-up calls and 50 measured calls on five deterministic batches (seed 42), with a fresh subprocess per batch size for memory sampling.

| Measurement | Value |
|---|---|
| Single-flow median latency, full pipeline (`pipeline_predict`) | 5.23 ms (p95 7.75 ms) |
| Single-flow median latency, application helper (`app_inference`) | 15.50 ms (p95 25.94 ms) |
| Maximum pipeline throughput (batch 10,000) | 765,336 flows/s |
| Maximum application-helper throughput (batch 10,000) | 314,558 flows/s |
| Classifier only, already preprocessed (batch 10,000) | 13.8 million flows/s |
| Serialized model | 1.16 MiB |
| Warm model load (median) | 1.43 ms |
| Largest sampled inference RSS | 212.56 MiB (process overhead included) |

Batching amortises preprocessing and call overhead: throughput rises from 180 flows/s at batch 1 to 765,336 flows/s at batch 10,000 for the pipeline. These are single-machine, historical-log measurements, not live network throughput, and they exclude SHAP explanation cost.

### Statistical tests

Main analysis on the 57,170 unique flows (duplicates would violate the independence assumption); results on the original data are given as a sensitivity check in `notebooks/07_statistical_tests.ipynb`. With n ≈ 57,000 almost every test is significant, so conclusions rest on **effect sizes**.

| # | Test | Question | Why this test | Result |
|---|---|---|---|---|
| 1 | Shapiro–Wilk, Brown–Forsythe | Are the ANOVA assumptions (normality, equal variances) met? | Must be checked before choosing between ANOVA and a rank-based test | Normality rejected in all four actions even after log1p (largest p = 2.1e-6); variances differ (W = 6,217, p < 1e-300) → **ANOVA is not valid, non-parametric tests are used** |
| 2 | Kruskal–Wallis + ε², BH correction | Does each numeric feature differ between actions? | Non-parametric alternative to ANOVA for 4 independent groups; 7 features tested, so false-discovery-rate correction | All 7 features differ (p < 1e-300). Largest effects: Elapsed Time ε² = 0.70, Packets 0.66, Bytes 0.61 |
| 3 | Dunn post-hoc (Holm) + Cliff's δ | Which pairs of actions differ? | Kruskal–Wallis only says that *some* group differs; Dunn uses the same ranks, δ measures each difference | Every pair with `allow` differs strongly (\|δ\| ≥ 0.7). Elapsed Time does **not** separate deny / drop / reset-both (δ ≈ 0, p = 1). deny vs reset-both differ on Bytes (δ = −0.50, p = 5e-7) but on only 54 flows |
| 4 | χ² of independence + Cramér's V | Are NAT source-port status and destination port associated with the action? | Two categorical variables; Cochran's rule checked; Monte Carlo p-value (999 permutations) when expected counts < 5 | NAT status: χ² = 55,264, df = 3, V = 0.98. Destination port (top 10 + other): χ² = 88,899, df = 30, V = 0.72, Monte Carlo p = 0.001 |
| 5 | Spearman ρ, BH correction | Which numeric features are redundant? | Skewed, non-normal data → rank correlation instead of Pearson | Volume features are almost collinear (Bytes Received–pkts_received ρ = 0.98, Bytes–Bytes Sent 0.95), which explains their near-zero permutation importance |
| 6 | Friedman | Do the three best models differ in CV macro-F1? | Non-parametric test for k ≥ 3 models evaluated on the same folds | χ² = 0.93, p = 0.63 → **no significant difference** |
| 7 | McNemar (exact) | Do Random Forest and Decision Tree make different errors on the test set? | Standard paired test for two classifiers on one test set | 0 discordant flows, p = 1 → no discordant correctness outcomes; no evidence of a difference. |

### Interpretation and final choice

- Random Forest, KNN and Decision Tree show no statistically significant difference detected among the top three on macro-F1 (Friedman p = 0.63). Following the selection rule fixed before looking at the test set (*among models with no significant difference, keep the simplest and fastest*), the **Decision Tree** is deployed: it can be read as firewall-like rules, and its scores separate the classes much better than KNN's (ROC-AUC 0.998 vs 0.931).
- The three large classes are almost perfectly classified (F1 ≥ 0.995). The limit is **`reset-both`**: 10 of its 11 test flows are predicted as `deny`, because both actions block the connection and have nearly identical traffic profiles. Only 43 training examples exist. Naive Bayes recalls all of them but wrongly labels about 31 % of `deny` flows as `reset-both`, a trade-off that is discussed in the report.
- The most important inputs (permutation importance on the test set) are **Elapsed Time** and **Destination Port**, followed by NAT Destination Port, Packets and Bytes Sent. The first split of the tree separates flows by duration; ports 445, 3389, 22 and 53 then route flows to `drop`, `reset-both`, `deny` and `allow` branches.
- **Limitations:** NAT ports and elapsed time may only be known after the firewall's decision (feature-availability analysis in `notebooks/03_model_training_evaluation.ipynb` and `reports/feature_availability.csv`); the data come from a single network; historical labels reflect one firewall policy, not ground truth.

---

## Repository structure

```text
├── .streamlit/                         Streamlit configuration
├── data/
│   ├── raw/log2.csv                    Original UCI dataset
│   └── processed/                      Group-aware train/test split
├── docs/
│   ├── latex/                          Report LaTeX sources and figures
│   ├── screenshots/                    Current application screenshots
│   └── Rapport_MiniProject.pdf         Final academic report
├── models/
│   ├── firewall_pipeline.joblib        Fitted preprocessing + classifier pipeline
│   ├── metadata.json                   Selected model, features, hyperparameters
│   └── metrics.json                    Test and cross-validation results shown in the app
├── notebooks/                          01 → 09 (see section 2)
├── reports/                            CSV outputs; tuning/, explainability/, optuna/, performance/
├── src/
│   ├── app.py                          Streamlit application entry point
│   ├── inference.py                    Loads the pipeline and predicts
│   ├── preprocessing.py                ColumnTransformer and feature sets
│   ├── models.py                       Model definitions and artifact loading
│   ├── statistical_tests.py            Statistical tests used in the EDA
│   ├── explainability.py               TreeSHAP engine and additivity checks
│   ├── validate_explainability.py      Reproducible SHAP validation report
│   ├── optuna_experiments.py           Optuna/XGBoost training-only studies
│   ├── benchmarking.py                 Latency, throughput and memory benchmark
│   ├── ui_explainability.py            SHAP panels for the application
│   ├── ui_shap_extras.py               Global and per-record SHAP views
│   ├── ui_performance.py               Computational performance page section
│   ├── ui_optimization.py              Optuna/XGBoost dashboard section
│   ├── visualization.py                Plotly figures
│   └── theme.py                        Application theme
├── tests/                              Automated tests (pytest, 156 tests)
├── README.md
├── README_APP_SETUP_USAGE.md           Application user guide
├── requirements.txt                    Full environment (notebooks + app)
├── requirements-app.txt                Application only
└── requirements-optuna.txt             Adds Optuna and XGBoost to requirements.txt
```

## Documentation

- **Academic report:** [docs/Rapport_MiniProject.pdf](docs/Rapport_MiniProject.pdf)
- **Application user guide:** [README_APP_SETUP_USAGE.md](README_APP_SETUP_USAGE.md)
- **Notebooks:** [notebooks/](notebooks/)
