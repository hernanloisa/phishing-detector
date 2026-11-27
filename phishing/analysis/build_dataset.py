"""Builds the domain-level dataset from the raw PhiUSIIL file.

Applies the cleaning rules of core.dataset and writes:
  data/processed/domains_<version>.csv            the dataset (not in git)
  data/processed/domains_<version>.metadata.json  counts and hashes (not in git)
  docs/tfi/reportes/01_dataset.json               the same counts, kept in git

The version name follows the course convention (dsYYYYMMDD_HHMMSS), and the metadata stores the SHA-256 of both the raw file and the output, 
so every model version can point to the exact dataset it was trained on.

Usage (from the phishing/ folder):
    python -m analysis.build_dataset
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from analysis.download_dataset import RAW_DIR, sha256
from analysis.explore import DEFAULT_CSV, REPORTS_DIR
from core.dataset import COLUMNS, build

PROCESSED_DIR = RAW_DIR.parent / "processed"


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--out-dir", type=Path, default=PROCESSED_DIR)
    parser.add_argument("--reports-dir", type=Path, default=REPORTS_DIR)
    args = parser.parse_args()

    print(f"Reading {args.csv} ...")
    raw = pd.read_csv(args.csv, encoding="utf-8-sig", usecols=["URL", "label"], low_memory=False)
    # PhiUSIIL: 1 = legitimate, 0 = phishing.
    dataframe, stats = build(raw["URL"], 1 - raw["label"].astype(int), source="phiusiil")

    now = datetime.now(timezone.utc)
    version = now.strftime("ds%Y%m%d_%H%M%S")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    out_csv = args.out_dir / f"domains_{version}.csv"
    dataframe.to_csv(out_csv, index=False)

    metadata = {
        "version": version,
        "created_at": now.isoformat(timespec="seconds"),
        "unit": "normalized hostname (no scheme, www, port, path or query)",
        "source": {"file": args.csv.name, "sha256": sha256(args.csv)},
        "columns": COLUMNS,
        "counts": stats,
        "output": {"file": out_csv.name, "sha256": sha256(out_csv)},
    }
    meta_path = args.out_dir / f"domains_{version}.metadata.json"
    meta_path.write_text(json.dumps(metadata, indent=2))
    args.reports_dir.mkdir(parents=True, exist_ok=True)
    (args.reports_dir / "01_dataset.json").write_text(json.dumps(metadata, indent=2))

    print(f"OK: {stats['output_rows']:,} hostnames -> {out_csv}")
    for key, value in stats.items():
        print(f"    {key}: {value:,}")
        
    print(f"Saved: {args.reports_dir / '01_dataset.json'}")


if __name__ == "__main__":
    main()
