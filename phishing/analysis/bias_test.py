"""Measures the two biases found in PhiUSIIL with "shortcut" models.

A shortcut model is deliberately blind: it only sees how the data is written,not what it says. If it still gets the class right, 
the dataset contains a shortcut that a real model would also learn.

1. Format shortcut: A logistic regression that only sees the URL writing (https, www, path, query, path depth) and nothing about the
 domain.
2. Structure shortcut: A logistic regression that only sees how many subdomains the normalized hostname has.

For each one there is an invariance test: legitimate hosts from the test set are rewritten the way any person would write them (without 
www, with http, with an inner page, with a subdomain) and we measure how many of them the shortcut model now flags as phishing. A model 
that understood phishing would give the same verdict for every row.

The script also checks that core.urls.normalize removes the format shortcut: every rewritten variant must normalize to the original 
hostname.

Output: docs/tfi/reportes/01_sesgo.json

Usage (from the phishing/ folder):
    python -m analysis.bias_test
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)
from sklearn.model_selection import train_test_split

from analysis.explore import DEFAULT_CSV, REPORTS_DIR, SEED, load, url_format
from core.urls import normalize

FORMAT_FEATURES = ["is_https", "has_www", "has_path", "has_query", "path_depth"]
STRUCTURE_FEATURES = ["n_subdomains"]

# How a person could write the same legitimate site. {h} is the hostname.
FORMAT_VARIANTS = {
    "original (https://www.host)": "https://www.{h}",
    "without www": "https://{h}",
    "http without www": "http://{h}",
    "inner page": "https://www.{h}/ayuda/contacto",
    "with query": "https://www.{h}/buscar?q=zapatillas",
}
# Legitimate subdomains that exist on almost every real site.
STRUCTURE_VARIANTS = {
    "original (host)": "{h}",
    "mail.host": "mail.{h}",
    "ayuda.host": "ayuda.{h}",
    "campus.host": "campus.{h}",
}


def metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict:
    true_negative, false_positive, false_negative, true_positive = confusion_matrix(y_true, y_pred, labels=[0, 1]).ravel()
    return {
        "accuracy": round(accuracy_score(y_true, y_pred), 4),
        "precision_phishing": round(precision_score(y_true, y_pred, zero_division=0), 4),
        "recall_phishing": round(recall_score(y_true, y_pred, zero_division=0), 4),
        "f1_phishing": round(f1_score(y_true, y_pred, zero_division=0), 4),
        "confusion_matrix": {
            "legitimate_ok (TN)": int(true_negative),
            "false_alarms (FP)": int(false_positive),
            "missed_phishing (FN)": int(false_negative),
            "phishing_detected (TP)": int(true_positive),
        },
    }


def shortcut(dataframe: pd.DataFrame, features: list[str], variants: dict, make_features) -> dict:
    """Trains a shortcut model on `features` and runs its invariance test."""
    y = dataframe["is_phishing"].to_numpy()

    idx_train, idx_test = train_test_split(
        np.arange(len(dataframe)), test_size=0.2, stratify=y, random_state=SEED
    )
    X = dataframe[features].astype(float).to_numpy()
    model = LogisticRegression(max_iter=1000)
    model.fit(X[idx_train], y[idx_train])

    result = {
        "features": features,
        "train_rows": int(len(idx_train)),
        "test_rows": int(len(idx_test)),
        "majority_class_baseline": round(float(max(y.mean(), 1 - y.mean())), 4),
        "test": metrics(y[idx_test], model.predict(X[idx_test])),
    }

    test = dataframe.iloc[idx_test]
    hosts = test.loc[test["is_phishing"] == 0, "hostname"].dropna()

    invariance = {}
    for name, template in variants.items():
        rows = [make_features(template.format(h=h)) for h in hosts]
        X_variant = pd.DataFrame(rows)[features].astype(float).to_numpy()
        invariance[name] = round(100 * float(model.predict(X_variant).mean()), 2)

    result["legitimate_test_hosts"] = int(len(hosts))
    result["pct_legitimate_flagged_as_phishing"] = invariance

    return result


def structure_features(raw: str) -> dict:
    n = normalize(raw)

    return {"n_subdomains": len(n.subdomain.split(".")) if n.subdomain else 0}


def normalization_check(dataframe: pd.DataFrame, n: int = 2000) -> dict:
    """Every format variant of a legitimate host must normalize to that host."""
    hosts = dataframe.loc[dataframe["is_phishing"] == 0, "hostname"].dropna()
    hosts = hosts.sample(min(n, len(hosts)), random_state=SEED)
    total = same = 0

    for str in hosts:
        for template in FORMAT_VARIANTS.values():
            total += 1
            same += normalize(template.format(h=str)).hostname == str

    return {"checked": total, "identical": same, "pct_identical": round(100 * same / total, 2)}


def print_block(title: str, r: dict) -> None:
    result = r["test"]
    print(f"\n== {title} (features: {', '.join(r['features'])})")
    print(f"accuracy {result['accuracy']:.2%} | precision {result['precision_phishing']:.2%} | "
          f"recall {result['recall_phishing']:.2%} | F1 {result['f1_phishing']:.2%} "
          f"(majority class alone: {r['majority_class_baseline']:.2%})")
    print(f"confusion matrix: {result['confusion_matrix']}")
    print(f"legitimate test hosts flagged as phishing ({r['legitimate_test_hosts']:,} hosts):")
    for name, value in r["pct_legitimate_flagged_as_phishing"].items():
        print(f"    {name:32}{value:>8}%")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--out-dir", type=Path, default=REPORTS_DIR)
    args = parser.parse_args()

    print(f"Reading {args.csv} ...")
    dataframe = load(args.csv)

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_file": args.csv.name,
        "rows": int(len(dataframe)),
        "split": {"test_size": 0.2, "stratified": True, "seed": SEED},
        "format_shortcut": shortcut(dataframe, FORMAT_FEATURES, FORMAT_VARIANTS, url_format),
        "structure_shortcut": shortcut(
            dataframe, STRUCTURE_FEATURES, STRUCTURE_VARIANTS, structure_features
        ),
        "normalization_check": normalization_check(dataframe),
    }

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out = args.out_dir / "01_sesgo.json"
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=False))

    print_block("1. Format shortcut", summary["format_shortcut"])
    print_block("2. Structure shortcut", summary["structure_shortcut"])
    normalization = summary["normalization_check"]

    print(f"\n== 3. Normalization check: {normalization['identical']:,} of {normalization['checked']:,} "
          f"variants normalize to the original host ({normalization['pct_identical']}%)")
    
    print(f"\nSaved: {out}")


if __name__ == "__main__":
    main()
