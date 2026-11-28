"""Re-measures the structure shortcut on the domain datasets, before and after Umbrella.

Same shortcut model and invariance test as analysis.bias_test (a logistic regression that only sees how many subdomains a hostname has), run on:
  - the stage 1 PhiUSIIL domain dataset (domains_ds*.csv)
  - the dataset with Umbrella subdomains added (combined_ds*.csv)
Only the data changes, so the comparison shows whether adding legitimate subdomains weakened the "has a subdomain -> phishing" shortcut.

Output: docs/tfi/reportes/02_sesgo_estructura.json

Usage (from the phishing/ folder):
    python -m analysis.structure_bias
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from analysis.add_umbrella import PROCESSED_DIR, latest
from analysis.bias_test import (
    STRUCTURE_FEATURES,
    STRUCTURE_VARIANTS,
    print_block,
    shortcut,
    structure_features,
)
from analysis.explore import REPORTS_DIR


def load_domains(path: Path) -> pd.DataFrame:
    dataframe = pd.read_csv(path, keep_default_na=False)
    sub = dataframe["subdomain"].astype(str)
    dataframe["n_subdomains"] = sub.str.count(r"\.").add(1).where(sub != "", 0)

    return dataframe


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )

    parser.add_argument("--before", type=Path, help="default: latest domains_ds*.csv")
    parser.add_argument("--after", type=Path, help="default: latest combined_ds*.csv")
    parser.add_argument("--out-dir", type=Path, default=REPORTS_DIR)
    args = parser.parse_args()

    paths = {
        "before (PhiUSIIL)": args.before or latest("domains_ds*.csv", PROCESSED_DIR),
        "after (PhiUSIIL + Umbrella)": args.after or latest("combined_ds*.csv", PROCESSED_DIR),
    }
    summary = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    
    for name, path in paths.items():
        print(f"Reading {path} ...")
        result = shortcut(load_domains(path), STRUCTURE_FEATURES, STRUCTURE_VARIANTS,
                          structure_features)
        result["file"] = path.name
        summary[name] = result
        print_block(f"Structure shortcut, {name}", result)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out = args.out_dir / "02_sesgo_estructura.json"
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    print(f"\nSaved: {out}")


if __name__ == "__main__":
    main()
