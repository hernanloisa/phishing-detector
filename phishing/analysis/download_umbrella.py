"""Downloads one dated Cisco Umbrella popularity list into data/raw/umbrella/.

The list ranks the 1 million most queried names in Cisco's DNS resolvers and,unlike most top lists, includes subdomains ("mail.example.com"). 
It is the source of legitimate hostnames with subdomains that PhiUSIIL lacks (see docs/tfi/01-datos-y-sesgo.md, section 5).

A fixed date is always used (Umbrella keeps one file per day), so the dataset can be rebuilt exactly. The page states no license: it is used 
for academic purposes and cited. Page: https://umbrella-static.s3-us-west-1.amazonaws.com/index.html

Usage (from the phishing/ folder):
    python -m analysis.download_umbrella                    # default date
    python -m analysis.download_umbrella --date 2026-11-20
    python -m analysis.download_umbrella --from-file ~/top-1m-2026-11-25.csv.zip --date 2026-11-25
"""

from __future__ import annotations

import argparse
import io
import json
import shutil
import urllib.request
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from analysis.download_dataset import RAW_DIR, sha256

DEFAULT_DATE = "2026-11-25"
URL_TEMPLATE = "https://s3-us-west-1.amazonaws.com/umbrella-static/top-1m-{day}.csv.zip"
PAGE = "https://umbrella-static.s3-us-west-1.amazonaws.com/index.html"
OUT_DIR = RAW_DIR / "umbrella"


def fetch_zip(url: str) -> bytes:
    print(f"Downloading {url} ...")
    with urllib.request.urlopen(url, timeout=300) as resp:
        return resp.read()


def extract_csv(zip_bytes: bytes, dest: Path) -> None:
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as file:
        member = next((namemember for namemember in file.namelist() if namemember.endswith(".csv")), None)

        if member is None:
            raise RuntimeError(f"no CSV inside the zip: {file.namelist()}")
        
        with file.open(member) as src, dest.open("wb") as out:
            shutil.copyfileobj(src, out)


def validate(path: Path) -> pd.DataFrame:
    """The file has no header: one "rank,name" pair per line."""
    dataframe = pd.read_csv(path, header=None, names=["rank", "name"], dtype={"name": str})

    if dataframe["rank"].dtype.kind not in "iu" or dataframe["name"].isna().any():
        raise ValueError(f"{path.name} does not look like an Umbrella list (rank,name)")
    
    return dataframe


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )

    parser.add_argument("--date", default=DEFAULT_DATE, help="list date, YYYY-MM-DD")
    parser.add_argument("--from-file", type=Path, help="fallback: a zip downloaded by hand")
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    args = parser.parse_args()

    day = date.fromisoformat(args.date).isoformat()  # fails early on a bad date
    url = URL_TEMPLATE.format(day=day)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    dest = args.out_dir / f"top-1m-{day}.csv"

    if args.from_file:
        zip_bytes = args.from_file.expanduser().read_bytes()
        origin = f"local file: {args.from_file}"
    else:
        zip_bytes, origin = fetch_zip(url), url
    extract_csv(zip_bytes, dest)

    dataframe = validate(dest)
    n_dots = dataframe["name"].str.count(r"\.")
    metadata = {
        "dataset": "Cisco Umbrella Popularity List (top 1 million)",
        "list_date": day,
        "page": PAGE,
        "license": "none stated on the page; used for academic purposes with citation",
        "origin": origin,
        "downloaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "file": dest.name,
        "sha256": sha256(dest),
        "rows": len(dataframe),
        "names_with_3_or_more_labels": int((n_dots >= 2).sum()),
    }
    (args.out_dir / f"top-1m-{day}.metadata.json").write_text(json.dumps(metadata, indent=2))

    print(f"OK: {len(dataframe):,} names -> {dest}")
    print(f"    names with 3 or more labels (a.b.c): {metadata['names_with_3_or_more_labels']:,}")
    print(f"    sha256: {metadata['sha256']}")


if __name__ == "__main__":
    main()
