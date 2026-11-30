"""Training service: loads the domain dataset, trains one algorithm and evaluates it.

Steps (course requirement 2.3):
  1.Load the dataset and drop the hostnames used as control cases, so the control check measures understanding and not memory;
  2. compute the lexical features (core.features);
  3.split 80/20 grouped by registrable domain (core.split);
  4. Train, measuring how long it takes;
  5. evaluate on train and on test, and run the control cases (core.controls).

Usage (from the phishing/ folder):
    python -m training.train --algorithm logreg
    python -m training.train --algorithm random_forest --params '{"n_estimators": 300}'
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)

from core.controls import evaluate as evaluate_controls
from core.controls import load_cases
from core.features import FEATURE_COLUMNS, extract_frame
from core.split import SEED, grouped_split
from training.models import DEFAULT_PARAMS, build_model
from training.registry import REGISTRY_DIR, save_version

REPO_ROOT = Path(__file__).resolve().parents[2]
PROCESSED_DIR = REPO_ROOT / "data" / "processed"
THRESHOLD = 0.5


def latest_dataset(folder: Path = PROCESSED_DIR) -> Path:
    files = sorted(folder.glob("combined_ds*.csv"))
    if not files:
        raise FileNotFoundError(f"no combined_ds*.csv in {folder} (run analysis.add_umbrella)")
    
    return files[-1]


def metrics(y_true: np.ndarray, proba: np.ndarray, threshold: float = THRESHOLD) -> dict:
    y_pred = (proba >= threshold).astype(int)
    true_negative, false_positive,  false_negative, true_positive = confusion_matrix(y_true, y_pred, labels=[0, 1]).ravel()
    return {
        "rows": int(len(y_true)),
        "accuracy": round(accuracy_score(y_true, y_pred), 4),
        "precision": round(precision_score(y_true, y_pred, zero_division=0), 4),
        "recall": round(recall_score(y_true, y_pred, zero_division=0), 4),
        "f1": round(f1_score(y_true, y_pred, zero_division=0), 4),
        "roc_auc": round(roc_auc_score(y_true, proba), 4) if len(set(y_true)) > 1 else None,
        "confusion_matrix": {"tn": int(true_negative), "fp": int(false_positive), "fn": int( false_negative), "tp": int(true_positive)},
    }


def train(dataframe: pd.DataFrame, algorithm: str, params: dict | None = None,
          seed: int = SEED) -> tuple[object, dict]:
    """Trains and evaluates one model. Returns (fitted pipeline, results)."""
    timings = {}
    controls = set(load_cases()["hostname"])
    excluded = dataframe["hostname"].isin(controls)
    dataframe = dataframe[~excluded].reset_index(drop=True)

    start = time.perf_counter()
    X = extract_frame(dataframe)[FEATURE_COLUMNS]
    y = dataframe["is_phishing"].to_numpy()
    timings["features_seconds"] = round(time.perf_counter() - start, 2)

    start = time.perf_counter()
    train_idx, test_idx = grouped_split(dataframe, seed=seed)
    timings["split_seconds"] = round(time.perf_counter() - start, 2)

    model = build_model(algorithm, params, seed=seed)
    start = time.perf_counter()
    model.fit(X.iloc[train_idx], y[train_idx])
    timings["train_seconds"] = round(time.perf_counter() - start, 2)

    start = time.perf_counter()
    proba_train = model.predict_proba(X.iloc[train_idx])[:, 1]
    proba_test = model.predict_proba(X.iloc[test_idx])[:, 1]
    timings["predict_seconds"] = round(time.perf_counter() - start, 2)
    timings["predict_ms_per_hostname"] = round(
        1000 * timings["predict_seconds"] / (len(train_idx) + len(test_idx)), 4)

    # Hard cases: phishing hosted under a domain that also has legitimate hosts.
    hard = dataframe["registrable_in_both_classes"].astype(str).str.lower().eq("true").to_numpy()
    hard_test = hard[test_idx]
    results = {
        "algorithm": algorithm,
        "params": {**DEFAULT_PARAMS[algorithm], **(params or {})},
        "seed": seed,
        "threshold": THRESHOLD,
        "rows": {"total": int(len(dataframe)), "excluded_control_hostnames": int(excluded.sum()),
                 "train": int(len(train_idx)), "test": int(len(test_idx))},
        "timings": timings,
        "train": metrics(y[train_idx], proba_train),
        "test": metrics(y[test_idx], proba_test),
        "test_hard_cases": (metrics(y[test_idx][hard_test], proba_test[hard_test])if hard_test.any() else None),
        "controls": evaluate_controls(lambda F: model.predict_proba(F[FEATURE_COLUMNS])[:, 1]),
    }
    return model, results


def print_results(result: dict) -> None:
    print(f"\n== {result['algorithm']} {result['params']}")
    print(f"rows: {result['rows']}")
    print(f"timings: {result['timings']}")
    for part in ("train", "test"):
        metrics = result[part]
        print(f"{part:5}: accuracy {metrics['accuracy']:.4f} | precision {metrics['precision']:.4f} | "
              f"recall {metrics['recall']:.4f} | F1 {metrics['f1']:.4f} | ROC-AUC {metrics['roc_auc']} | "
              f"{metrics['confusion_matrix']}")
        
    if result["test_hard_cases"]:
        hard_cases = result["test_hard_cases"]
        print(f"hard cases in test ({hard_cases['rows']}): accuracy {hard_cases['accuracy']:.4f} | "
              f"recall {hard_cases['recall']:.4f}")
        
    controls = result["controls"]
    print(f"controls: {'PASSED' if controls['passed'] else 'FAILED'} (mandatory: {controls['mandatory_group']})")
    for name, g in controls["groups"].items():
        print(f"    {name:17} {g['correct']}/{g['cases']} correct, {g['pct_flagged']}% flagged")
        for mistake  in g["mistakes"]:
            print(f"        mistake: {mistake ['hostname']} (score {mistake ['score']})")


def print_comparison(comparison: dict) -> None:
    if comparison["previous_version"] is None:
        print("comparison: first version, nothing to compare with")
        return
    
    note = "" if comparison["same_dataset"] else " (WARNING: different dataset, not comparable)"
    print(f"comparison with {comparison['previous_version']} ({comparison['previous_algorithm']}){note}:")
    print(f"    test deltas: {comparison['test_deltas']}")
    print(f"    improved F1: {comparison['improved_f1']} | controls passed: {comparison['controls_passed']}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--algorithm", choices=sorted(DEFAULT_PARAMS), default="logreg")
    parser.add_argument("--params", type=json.loads, default=None, help="JSON overriding the default hyperparameters")
    parser.add_argument("--dataset", type=Path, help="default: latest combined_ds*.csv")
    parser.add_argument("--registry", type=Path, default=REGISTRY_DIR)
    parser.add_argument("--no-save", action="store_true", help="train and print, save nothing")
    args = parser.parse_args()

    path = args.dataset or latest_dataset()
    print(f"Dataset: {path}")
    dataframe = pd.read_csv(path, keep_default_na=False)
    model, results = train(dataframe, args.algorithm, args.params)
    print_results(results)
    if args.no_save:
        return

    metadata = save_version(model, results, dataset_path=path, registry=args.registry)
    print(f"\nSaved version {metadata['version']} "
          f"({metadata['model_file']['size_kb']} KB) in {args.registry / metadata['version']}")
    print_comparison(metadata["comparison"])


if __name__ == "__main__":
    main()