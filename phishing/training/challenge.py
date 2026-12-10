"""Champion / challenger (TFI stage 10).

  1. Train the challenger on the CT dataset (training/ct_dataset.py) with the
     champion's algorithm and hyperparameters: only the data changes.
  2. Save it in the registry and register it in model_versions.
  3. Score BOTH models on data neither of them was trained on:
       base   the original population (PhiUSIIL + Umbrella), only hostnames in
              the test split of both models (adding rows moves the split; the
              champion must not be scored on its own training rows)
       ct     the CT rows of the challenger's test split (feed positives and
              stream negatives): the champion never saw CT
       fresh  feed labels published after the dataset cutoff (recall only)
  4. Promote only if every rule holds (RULES): better precision-recall on CT,
     no real loss on the base population or on fresh labels, control cases
     passed. Otherwise it stays a rejected candidate, with the reason.
  5. The decision goes to training_runs; a promotion activates the version in
     model_versions. Deploying it is a separate step (make phishing-model-activate).

  python -m training.challenge          # needs DATABASE_URL
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
from sklearn.metrics import average_precision_score

from core.controls import load_cases
from core.dataset import build
from core.features import FEATURE_COLUMNS, extract_frame
from core.split import SEED, grouped_split
from db import storage
from training.registry import REGISTRY_DIR, load_metadata, load_model, save_version
from training.train import PROCESSED_DIR, THRESHOLD, metrics, train

CT_SOURCES = {"feeds", "ct_stream"}
REPORTS_DIR = PROCESSED_DIR.parents[1] / "docs" / "tfi" / "reportes"
RULES = {
    "min_ct_average_precision_gain": 0.01,
    "max_base_recall_drop": 0.02,
    "max_fresh_recall_drop": 0.05,
    "min_fresh_rows": 20,
}


def test_split(df: pd.DataFrame, seed: int = SEED) -> pd.DataFrame:
    """The test rows train() holds out for this dataset (same control exclusion, same grouped split)."""
    controls = set(load_cases()["hostname"])
    df = df[~df["hostname"].isin(controls)].reset_index(drop=True)
    _, test_idx = grouped_split(df, seed=seed)
    return df.iloc[test_idx].reset_index(drop=True)


def score(model, df: pd.DataFrame) -> np.ndarray:
    if df.empty:
        return np.array([])
    return model.predict_proba(extract_frame(df)[FEATURE_COLUMNS])[:, 1]


def evaluate(y: np.ndarray, proba: np.ndarray) -> dict:
    if len(y) == 0:
        return {"rows": 0}
    out = metrics(y, proba)
    out["rows"] = int(len(y))
    out["average_precision"] = round(float(average_precision_score(y, proba)), 4) if len(set(y)) > 1 else None
    out["flagged_share"] = round(float((proba >= THRESHOLD).mean()), 4)
    return out


def decide(champion: dict, challenger: dict, controls_passed: bool, rules: dict = RULES) -> tuple[bool, list[str]]:
    """champion / challenger: segment -> evaluate() output. Returns (promote, reasons against)."""
    reasons = []
    gain = (challenger["ct"].get("average_precision") or 0) - (champion["ct"].get("average_precision") or 0)
    if gain < rules["min_ct_average_precision_gain"]:
        reasons.append(f"CT average precision gain {gain:+.4f} < {rules['min_ct_average_precision_gain']}")
    drop = champion["base"]["recall"] - challenger["base"]["recall"]
    if drop > rules["max_base_recall_drop"]:
        reasons.append(f"base recall drop {drop:.4f} > {rules['max_base_recall_drop']}")
    if champion["fresh"].get("rows", 0) >= rules["min_fresh_rows"]:
        fresh_drop = champion["fresh"]["recall"] - challenger["fresh"]["recall"]
        if fresh_drop > rules["max_fresh_recall_drop"]:
            reasons.append(f"fresh recall drop {fresh_drop:.4f} > {rules['max_fresh_recall_drop']}")
    if not controls_passed:
        reasons.append("control cases failed")
    return not reasons, reasons


def fetch_fresh(conn: psycopg.Connection, cutoff: datetime, known: set[str]) -> pd.DataFrame:
    """Feed labels observed after the cutoff that are not in the training data."""
    rows = conn.execute("SELECT DISTINCT hostname FROM late_labels "
                        "WHERE is_phishing AND NOT baseline AND observed_at >= %s", (cutoff,)).fetchall()
    hosts = sorted({row[0] for row in rows} - known)
    fresh, _ = build(pd.Series(hosts, dtype=str), pd.Series([1] * len(hosts)), source="fresh")
    return fresh


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dataset", type=Path, help="default: latest ct_ds*.csv")
    parser.add_argument("--champion", help="default: the active version in model_versions")
    parser.add_argument("--registry", type=Path, default=REGISTRY_DIR)
    args = parser.parse_args()

    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        sys.exit("DATABASE_URL is required")
    dataset_path = args.dataset or max(PROCESSED_DIR.glob("ct_ds*.csv"))
    dataset_meta = json.loads(dataset_path.with_suffix(".metadata.json").read_text())
    cutoff = datetime.fromisoformat(dataset_meta["data_cutoff"])
    df = pd.read_csv(dataset_path)

    with psycopg.connect(database_url) as conn:
        champion = args.champion or storage.active_version(conn)
        champion_meta = load_metadata(champion, args.registry)
        champion_model = load_model(champion, args.registry)
        algorithm = champion_meta["results"]["algorithm"]
        params = champion_meta["results"]["params"]
        run_id = storage.start_training_run(conn, algorithm, params, dataset_path.name)
        try:
            print(f"training the challenger: {algorithm} {params} on {dataset_path.name} ({len(df)} rows)")
            model, results = train(df, algorithm, params)
            meta = save_version(model, results, dataset_path, registry=args.registry)
            version = meta["version"]
            storage.register_version(conn, meta)
            controls_passed = conn.execute("SELECT controls_passed FROM model_versions WHERE version = %s",
                                           (version,)).fetchone()[0]

            champion_base = pd.read_csv(PROCESSED_DIR / champion_meta["dataset"]["file"])
            champion_test = set(test_split(champion_base)["hostname"])
            test = test_split(df)
            segments = {
                "base": test[~test["source"].isin(CT_SOURCES) & test["hostname"].isin(champion_test)],
                "ct": test[test["source"].isin(CT_SOURCES)],
                "fresh": fetch_fresh(conn, cutoff, set(df["hostname"])),
            }
            scores = {"champion": {}, "challenger": {}}
            for name, segment in segments.items():
                y = segment["is_phishing"].to_numpy()
                scores["champion"][name] = evaluate(y, score(champion_model, segment))
                scores["challenger"][name] = evaluate(y, score(model, segment))

            promote, reasons = decide(scores["champion"], scores["challenger"], controls_passed)
            if promote:
                storage.activate_version(conn, version)
            storage.finish_training_run(conn, run_id, "promoted" if promote else "rejected", version,
                                        "; ".join(reasons) or "every promotion rule passed")
        except BaseException as error:   # also Ctrl+C: the run is closed as failed, never left open
            storage.finish_training_run(conn, run_id, "failed", None, repr(error)[:500])
            raise

    report = {"champion": champion, "challenger": version, "dataset": dataset_path.name,
              "data_cutoff": dataset_meta["data_cutoff"], "rules": RULES, "controls_passed": controls_passed,
              "promoted": promote, "reasons": reasons, "scores": scores}
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    (REPORTS_DIR / f"challenge_{version}.json").write_text(json.dumps(report, indent=2))

    print(f"\n{'segment':8} {'rows':>7} | {'champion AP':>11} {'recall':>7} {'flagged':>8} | "
          f"{'challenger AP':>13} {'recall':>7} {'flagged':>8}")
    for name in segments:
        a, b = scores["champion"][name], scores["challenger"][name]
        print(f"{name:8} {a['rows']:>7} | {str(a.get('average_precision')):>11} {a.get('recall', '-'):>7} "
              f"{a.get('flagged_share', '-'):>8} | {str(b.get('average_precision')):>13} "
              f"{b.get('recall', '-'):>7} {b.get('flagged_share', '-'):>8}")
    print(f"\ncontrols passed: {controls_passed}")
    print(f"{'PROMOTED' if promote else 'REJECTED'}: {version}" + ("" if promote else f" ({'; '.join(reasons)})"))


if __name__ == "__main__":
    main()
