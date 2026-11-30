"""Ablation: how much does LightGBM depend on its two heaviest features?

Feature importance said that "tld" and the digit counts carry two thirds of the model's gain. Importance alone can mislead (correlated features share it),
so this trains the same model again without them and compares on the same test set:

  all features           the reference
  without tld            no TLD at all
  without digits         no n_digits, digit_ratio or max_digit_run
  without tld or digits  neither

If F1 drops a lot, the model depends on that signal; if it drops a little, the other features make up for it and the model does not hang on one variable.
Nothing is saved as a model version: this is an analysis.

Output: docs/tfi/reportes/02_ablacion.json

Usage (from the phishing/ folder):
    python -m analysis.ablation
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import pandas as pd
from lightgbm import LGBMClassifier
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

from analysis.explore import REPORTS_DIR
from core.controls import evaluate as evaluate_controls
from core.controls import load_cases
from core.features import FEATURE_COLUMNS, NUMERIC_FEATURES, extract_frame
from core.split import SEED, grouped_split
from training.models import DEFAULT_PARAMS, MIN_TLD_COUNT
from training.train import latest_dataset, metrics

DIGITS = ["n_digits", "digit_ratio", "max_digit_run"]
VARIANTS = {
    "all features": [],
    "without tld": ["tld"],
    "without digits": DIGITS,
    "without tld or digits": ["tld", *DIGITS],
}


def build(dropped: list[str], seed: int = SEED) -> Pipeline:
    numeric = [feature for feature in NUMERIC_FEATURES if feature not in dropped]
    parts = [("numeric", "passthrough", numeric)]
    if "tld" not in dropped:
        tld = OneHotEncoder(handle_unknown="infrequent_if_exist", min_frequency=MIN_TLD_COUNT)
        parts.append(("tld", tld, ["tld"]))
    classifier = LGBMClassifier(random_state=seed, n_jobs=-1, verbose=-1,
                                **DEFAULT_PARAMS["lightgbm"])
    return Pipeline([("encode", ColumnTransformer(parts)), ("classify", classifier)])


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--dataset", type=Path, help="default: latest combined_ds*.csv")
    parser.add_argument("--out-dir", type=Path, default=REPORTS_DIR)
    args = parser.parse_args()

    path = args.dataset or latest_dataset()
    print(f"Dataset: {path}")
    dataframe = pd.read_csv(path, keep_default_na=False)
    controls_hosts = set(load_cases()["hostname"])
    dataframe = dataframe[~dataframe["hostname"].isin(controls_hosts)].reset_index(drop=True)
    X = extract_frame(dataframe)[FEATURE_COLUMNS]
    y = dataframe["is_phishing"].to_numpy()
    train_idx, test_idx = grouped_split(dataframe)

    results = {}
    for name, dropped in VARIANTS.items():
        model = build(dropped)
        start = time.perf_counter()
        model.fit(X.iloc[train_idx], y[train_idx])
        seconds = round(time.perf_counter() - start, 2)
        test = metrics(y[test_idx], model.predict_proba(X.iloc[test_idx])[:, 1])
        controls = evaluate_controls(
            lambda features: model.predict_proba(features[FEATURE_COLUMNS])[:, 1]
        )
        results[name] = {
            "dropped": dropped,
            "train_seconds": seconds,
            "test": test,
            "controls_correct": sum(g["correct"] for g in controls["groups"].values()),
            "controls_cases": sum(g["cases"] for g in controls["groups"].values()),
            "controls_passed": controls["passed"],
        }

    reference = results["all features"]["test"]
    print(f"\n{'':24}{'F1':>8}{'ΔF1':>8}{'recall':>9}{'precision':>11}{'ROC-AUC':>9}  controls")
    for name, result in results.items():
        test = result["test"]
        result["delta_f1"] = round(test["f1"] - reference["f1"], 4)
        print(f"{name:24}{test['f1']:>8.4f}{result['delta_f1']:>+8.4f}{test['recall']:>9.4f}"
              f"{test['precision']:>11.4f}{test['roc_auc']:>9.4f}  "
              f"{result['controls_correct']}/{result['controls_cases']}")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out = args.out_dir / "02_ablacion.json"
    out.write_text(json.dumps({"dataset": path.name, "params": DEFAULT_PARAMS["lightgbm"],
                               "variants": results}, indent=2))
    print(f"\nSaved: {out}")


if __name__ == "__main__":
    main()
