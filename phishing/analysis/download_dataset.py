"""Downloads the PhiUSIIL dataset into data/raw/ together with its metadata.
Source: Prasad, A. & Chandra, S. (2024). PhiUSIIL Phishing URL (Website) [Dataset]. UCI Machine Learning Repository.
https://doi.org/10.1016/j.cose.2023.103545 - CC BY 4.0.

The dataset is fetched with the official UCI library, ucimlrepo (id=967).

Usage (from the phishing/ folder):
    python -m analysis.download_dataset
    python -m analysis.download_dataset --from-file ~/PhiUSIIL_Phishing_URL_Dataset.csv

--from-file is a fallback for when the UCI site is down: download the CSV by hand from the dataset page and point to it.

The SHA-256 hash stored in metadata.json lets every model version prove it was trained on exactly the same file.
"""

from __future__ import annotations
import argparse
import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

UCI_ID = 967
UCI_PAGE = "https://archive.ics.uci.edu/dataset/967/phiusiil+phishing+url+dataset"
CSV_NAME = "PhiUSIIL_Phishing_URL_Dataset.csv"
REQUIRED_COLUMNS = {"URL", "label"}

REPO_ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = REPO_ROOT / "data" / "raw"


def sha256(path: Path) -> str:
    """Hash of the file, read in 1 MB chunks so memory use stays low."""
    hash = hashlib.sha256()

    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            hash.update(chunk)

    return hash.hexdigest()


def download_ucimlrepo(dest: Path) -> dict:
    """Fetches the dataset with ucimlrepo and writes it as a single CSV. Returns the UCI metadata fields worth keeping."""
    from ucimlrepo import fetch_ucirepo

    print(f"Downloading with ucimlrepo (id={UCI_ID}) ...")
    dataset = fetch_ucirepo(id=UCI_ID)

    #ucimlrepo splits ids, features and target: join them back as in the CSV.
    parts = [p for p in (dataset.data.ids, dataset.data.features, dataset.data.targets) if p is not None]
    pd.concat(parts, axis=1).to_csv(dest, index=False)

    uci = dict(dataset.metadata)
    keep = ("uci_id", "name", "repository_url", "data_url", "num_instances", "last_updated")

    return {key: uci[key] for key in keep if key in uci}


def validate(path: Path) -> pd.DataFrame:
    """Reads the CSV and checks it has the expected shape."""

    dataframe = pd.read_csv(path, encoding="utf-8-sig", low_memory=False)
    missing = REQUIRED_COLUMNS - set(dataframe.columns)

    if missing:
        raise ValueError(f"missing columns in {path.name}: {sorted(missing)}")
    
    labels = set(dataframe["label"].unique())

    if not labels <= {0, 1}:
        raise ValueError(f"unexpected labels {labels} (expected 0 = phishing, 1 = legitimate)")
    
    return dataframe


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )

    parser.add_argument("--from-file", type=Path, help="fallback: use a CSV downloaded by hand")
    parser.add_argument("--out-dir", type=Path, default=RAW_DIR)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    dest = args.out_dir / CSV_NAME

    if args.from_file:
        shutil.copyfile(args.from_file.expanduser(), dest)
        origin, uci = f"local file: {args.from_file}", {}
    else:
        uci = download_ucimlrepo(dest)
        origin = f"ucimlrepo id={UCI_ID}"

    dataframe = validate(dest)
    counts = {int(key): int(value) for key, value in dataframe["label"].value_counts().items()}
    metadata = {
        "dataset": "PhiUSIIL Phishing URL (Website)",
        "citation": "Prasad, A. & Chandra, S. (2024). UCI Machine Learning Repository. "
                    "https://doi.org/10.1016/j.cose.2023.103545",
        "license": "CC BY 4.0",
        "page": UCI_PAGE,
        "origin": origin,
        "uci_metadata": uci,
        "downloaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "file": dest.name,
        "sha256": sha256(dest),
        "rows": len(dataframe),
        "columns": len(dataframe.columns),
        "label_meaning": {"0": "phishing", "1": "legitimate"},
        "rows_by_label": {str(k): v for k, v in sorted(counts.items())},
    }
    (args.out_dir / "metadata.json").write_text(json.dumps(metadata, indent=2, default=str))

    print(f"OK: {len(dataframe):,} rows -> {dest}")
    print(f"    phishing (0): {counts.get(0, 0):,} | legitimate (1): {counts.get(1, 0):,}")
    print(f"    sha256: {metadata['sha256']}")


if __name__ == "__main__":
    main()
