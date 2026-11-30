"""Hyperparameter search with 5-fold cross-validation, then a new version.

How it works:
  1. The same data preparation as training.train: control hostnames out, lexical features, the same 80/20 grouped split (same seed).
  2. Every combination of PARAM_GRIDS[algorithm] is trained 5 times on the training part only, each time leaving one fold out to score it. Folds
     are grouped by registrable domain, like the train/test split. The test part is never touched while choosing.
  3. The combination with the best mean F1 across the 5 folds is trained on the whole training part, evaluated on test and saved as a new version,
     with the full cross-validation table in its metadata.

Usage (from the phishing/ folder):
    python -m training.tune --algorithm random_forest
    python -m training.tune --algorithm random_forest --grid '{"max_depth": [10, 20]}'
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import pandas as pd
from sklearn.model_selection import GridSearchCV

from core.controls import load_cases
from core.features import FEATURE_COLUMNS, extract_frame
from core.split import SEED, cv_splitter, grouped_split
from training.models import DEFAULT_PARAMS, build_model
from training.registry import REGISTRY_DIR, save_version
from training.train import latest_dataset, print_results, train

SCORING = "f1"
# Kept small on purpose: every combination is trained 5 times on ~150,000 rows.
PARAM_GRIDS = {
    "logreg": {"C": [0.1, 1.0, 10.0]},
    "random_forest": {"n_estimators": [100], "max_depth": [None, 20],
                      "min_samples_leaf": [1, 5]},
    "lightgbm": {"n_estimators": [300], "learning_rate": [0.05, 0.1],
                 "num_leaves": [31, 127]},
}


def cross_validate(dataframe: pd.DataFrame, algorithm: str, grid: dict, seed: int = SEED) -> dict:
    """Grid search on the training part of the split. Returns best params and the table."""
    dataframe = dataframe[~dataframe["hostname"].isin(set(load_cases()["hostname"]))].reset_index(drop=True)
    X = extract_frame(dataframe)[FEATURE_COLUMNS]
    y = dataframe["is_phishing"].to_numpy()
    train_idx, _ = grouped_split(dataframe, seed=seed)

    search = GridSearchCV(
        build_model(algorithm, seed=seed),
        param_grid={f"classify__{key}": value for key, value in grid.items()},
        scoring={"f1": "f1", "recall": "recall", "precision": "precision"},
        refit=False,
        cv=cv_splitter(seed=seed),
        n_jobs=1,  # the forest already uses every core
    )
    start = time.perf_counter()
    search.fit(X.iloc[train_idx], y[train_idx], groups=dataframe["registrable_domain"].to_numpy()[train_idx])
    seconds = round(time.perf_counter() - start, 2)

    search_results = search.cv_results_
    table = []
    for i, params in enumerate(search_results["params"]):
        table.append({
            "params": {key.removeprefix("classify__"): value for key, value in params.items()},
            "mean_f1": round(float(search_results["mean_test_f1"][i]), 4),
            "std_f1": round(float(search_results["std_test_f1"][i]), 4),
            "mean_recall": round(float(search_results["mean_test_recall"][i]), 4),
            "mean_precision": round(float(search_results["mean_test_precision"][i]), 4),
            "mean_fit_seconds": round(float(search_results["mean_fit_time"][i]), 2),
        })
    best = max(table, key=lambda row: row["mean_f1"])
    return {"folds": 5, "scoring": SCORING, "grid": grid, "seconds": seconds,
            "table": table, "best_params": best["params"]}


def print_cv(cv_results: dict) -> None:
    print(f"\n== cross-validation ({cv_results['folds']} folds, {cv_results['seconds']} s)")
    for row in sorted(cv_results["table"], key=lambda r: -r["mean_f1"]):
        mark = "  <- best" if row["params"] == cv_results["best_params"] else ""
        print(f"    {row['params']}: F1 {row['mean_f1']:.4f} ± {row['std_f1']:.4f} | "
              f"recall {row['mean_recall']:.4f} | precision {row['mean_precision']:.4f}{mark}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--algorithm", choices=sorted(DEFAULT_PARAMS), default="random_forest")
    parser.add_argument("--grid", type=json.loads, default=None, help="JSON replacing the default grid")
    parser.add_argument("--dataset", type=Path, help="default: latest combined_ds*.csv")
    parser.add_argument("--registry", type=Path, default=REGISTRY_DIR)
    args = parser.parse_args()

    path = args.dataset or latest_dataset()
    print(f"Dataset: {path}")
    dataframe = pd.read_csv(path, keep_default_na=False)
    grid = args.grid or PARAM_GRIDS[args.algorithm]
    cv_results = cross_validate(dataframe, args.algorithm, grid)
    print_cv(cv_results)

    model, results = train(dataframe, args.algorithm, cv_results["best_params"])
    results["cross_validation"] = cv_results
    print_results(results)
    metadata = save_version(model, results, dataset_path=path, registry=args.registry)
    print(f"\nSaved version {metadata['version']} "
          f"({metadata['model_file']['size_kb']} KB) in {args.registry / metadata['version']}")
    comparison = metadata["comparison"]
    if comparison["previous_version"]:
        print(f"comparison with {comparison['previous_version']} "
              f"({comparison['previous_algorithm']}): {comparison['test_deltas']} | "
              f"improved F1: {comparison['improved_f1']}")


if __name__ == "__main__":
    main()
