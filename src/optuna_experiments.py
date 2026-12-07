"""Training-only grouped CV experiments. Run from repo root with -m src.optuna_experiments."""
import argparse
import hashlib
import json
import platform
import time
from pathlib import Path

import numpy as np
import pandas as pd
import optuna
import sklearn
import xgboost
from sklearn.ensemble import RandomForestClassifier
from sklearn.tree import DecisionTreeClassifier
from sklearn.metrics import f1_score, balanced_accuracy_score, recall_score, precision_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import Pipeline
from src.preprocessing import make_preprocessor, get_feature_columns

ROOT = Path(__file__).resolve().parents[1]
CLASSES = ['allow', 'deny', 'drop', 'reset-both']
SEED = 42


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def scores(model, X, y, splits):
    records = []
    for k, (tr, va) in enumerate(splits, 1):
        model.fit(X.iloc[tr], y[tr])
        pred = model.predict(X.iloc[va])
        records.append(dict(fold=k,
            macro_f1=float(f1_score(y[va], pred, labels=range(4), average='macro', zero_division=0)),
            balanced_accuracy=float(balanced_accuracy_score(y[va], pred)),
            rare_recall=float(recall_score(y[va], pred, labels=[3], average='macro', zero_division=0)),
            rare_precision=float(precision_score(y[va], pred, labels=[3], average='macro', zero_division=0)),
            rare_support=int((y[va] == 3).sum())))
    return records


def suggest(trial, name):
    if name == 'random_forest':
        return dict(n_estimators=trial.suggest_int('n_estimators', 50, 200, step=50),
            max_depth=trial.suggest_int('max_depth', 8, 30),
            min_samples_leaf=trial.suggest_int('min_samples_leaf', 1, 5),
            max_features=trial.suggest_categorical('max_features', ['sqrt', 'log2', 0.5]),
            class_weight=trial.suggest_categorical('class_weight', [None, 'balanced', 'balanced_subsample']))
    return dict(n_estimators=trial.suggest_int('n_estimators', 50, 250, step=50),
        max_depth=trial.suggest_int('max_depth', 3, 8),
        learning_rate=trial.suggest_float('learning_rate', 0.02, 0.3, log=True),
        min_child_weight=trial.suggest_float('min_child_weight', 0.1, 5, log=True),
        subsample=trial.suggest_float('subsample', 0.7, 1.0),
        colsample_bytree=trial.suggest_float('colsample_bytree', 0.7, 1.0),
        reg_lambda=trial.suggest_float('reg_lambda', 0.01, 10, log=True))


def pipeline(name, params):
    pre = make_preprocessor('full')
    if name == 'decision_tree':
        est = DecisionTreeClassifier(random_state=SEED, **params)
    elif name == 'random_forest':
        est = RandomForestClassifier(random_state=SEED, n_jobs=2, **params)
    else:
        # Preserve numerical zeros rather than treating sparse absent entries as missing.
        pre.set_params(sparse_threshold=0.0)
        est = xgboost.XGBClassifier(objective='multi:softprob', num_class=4,
            eval_metric='mlogloss', tree_method='hist', n_jobs=2, random_state=SEED, **params)
    return Pipeline([('preprocessing', pre), ('classifier', est)])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--trials', type=int, default=15)
    ap.add_argument('--timeout', type=int, default=600, help='Seconds per study; current trial can finish')
    ap.add_argument('--output', type=Path, required=True)
    args = ap.parse_args()
    if args.trials < 1 or args.timeout < 1:
        ap.error('positive trials and timeout required')
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    # Use a fresh directory to avoid mixing reports from different runs.
    if any(out.iterdir()):
        ap.error('output directory must be empty; choose a new directory')
    data = ROOT / 'data/processed/train.csv'
    meta_path = ROOT / 'models/metadata.json'
    model_path = ROOT / 'models/firewall_pipeline.joblib'
    hashes = {str(p.relative_to(ROOT)): sha(p) for p in (data, meta_path, model_path)}
    df = pd.read_csv(data)
    X = df[get_feature_columns('full')]
    y = df.Action.str.strip().str.lower().map(dict(zip(CLASSES, range(4))))
    if y.isna().any():
        raise ValueError('Unexpected class label')
    y = y.to_numpy(dtype=int)
    groups = pd.util.hash_pandas_object(X, index=False).to_numpy()
    splits = list(StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=SEED).split(X, y, groups))
    for tr, va in splits:
        assert not set(groups[tr]) & set(groups[va])
        assert set(y[tr]) == set(range(4)) and set(y[va]) == set(range(4))
    summary, folds = [], []
    def record(name, rows, elapsed, trials, params):
        frame = pd.DataFrame(rows)
        folds.extend(dict(model=name, **r) for r in rows)
        summary.append(dict(model=name, cv_macro_f1=frame.macro_f1.mean(),
            cv_macro_f1_std=frame.macro_f1.std(ddof=0),
            cv_balanced_accuracy=frame.balanced_accuracy.mean(),
            cv_rare_recall=frame.rare_recall.mean(), cv_rare_precision=frame.rare_precision.mean(),
            elapsed_seconds=elapsed, completed_trials=trials, best_params=json.dumps(params)))
        pd.DataFrame(summary).to_csv(out / 'comparison.csv', index=False)
        pd.DataFrame(folds).to_csv(out / 'best_fold_scores.csv', index=False)
    meta = json.loads(meta_path.read_text())
    params = {k.removeprefix('classifier__'): v for k,v in meta['best_params'].items()}
    start = time.perf_counter()
    record('decision_tree_reference', scores(pipeline('decision_tree', params), X, y, splits), time.perf_counter()-start, 0, params)
    for name in ('random_forest', 'xgboost'):
        def objective(trial):
            params = suggest(trial, name)
            rows = scores(pipeline(name, params), X, y, splits)
            trial.set_user_attr('fold_scores', rows)
            return float(np.mean([r['macro_f1'] for r in rows]))
        study = optuna.create_study(direction='maximize', sampler=optuna.samplers.TPESampler(seed=SEED, n_startup_trials=5))
        start = time.perf_counter()
        study.optimize(objective, n_trials=args.trials, timeout=args.timeout, n_jobs=1)
        elapsed = time.perf_counter()-start
        study.trials_dataframe().to_csv(out / f'{name}_trials.csv', index=False)
        best = study.best_trial
        completed = sum(t.state == optuna.trial.TrialState.COMPLETE for t in study.trials)
        record(name+'_optuna', best.user_attrs['fold_scores'], elapsed, completed, best.params)
    assert all(sha(ROOT/p)==h for p,h in hashes.items()), 'Input artifact changed'
    (out/'environment.json').write_text(json.dumps(dict(python=platform.python_version(),
        sklearn=sklearn.__version__, optuna=optuna.__version__, xgboost=xgboost.__version__,
        numpy=np.__version__, pandas=pd.__version__, seed=SEED, train_rows=len(X), folds=5,
        trials_requested=args.trials, timeout_seconds_per_study=args.timeout, estimator_jobs=2,
        hashes=hashes, scope='Training-only CV; optimized CV scores are selection estimates, not independent test scores.'), indent=2))
    print(pd.DataFrame(summary).drop(columns='best_params').to_string(index=False))
    print('Saved:',out)


if __name__ == '__main__':
    main()
