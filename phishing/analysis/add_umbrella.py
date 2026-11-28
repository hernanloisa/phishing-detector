"""Adds legitimate hostnames with subdomains from Cisco Umbrella to the dataset.

PhiUSIIL's legitimate URLs are almost all bare domains, so a model learns "has a subdomain -> phishing" (docs/tfi/01-datos-y-sesgo.md, section 5.1).
This script adds subdomains of domains that are already legitimate in PhiUSIIL (mail.google.com when google.com is legitimate):

  - the parent domain backs the label: it comes from PhiUSIIL's legitimate list;
  - any hostname or registrable domain labeled phishing is excluded;
  - at most --per-domain hostnames per registrable domain, taking the most popular ones by Umbrella rank, so a few huge sites do not dominate;
  - no filter on how the name looks (length, digits): that would create a new shortcut ("short subdomain -> legitimate").

Outputs:
  data/processed/combined_<version>.csv            dataset (not in git)
  data/processed/combined_<version>.metadata.json  counts, hashes, parameters
  docs/tfi/reportes/02_umbrella.json               the same metadata, in git

Usage (from the phishing/ folder):
    python -m analysis.add_umbrella                  # latest files, 5 per domain
    python -m analysis.add_umbrella --per-domain 10
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from analysis.download_dataset import RAW_DIR, sha256
from analysis.explore import REPORTS_DIR, SEED
from core.dataset import COLUMNS
from core.urls import normalize

PROCESSED_DIR = RAW_DIR.parent / "processed"
UMBRELLA_DIR = RAW_DIR / "umbrella"


def latest(pattern: str, folder: Path) -> Path:
    files = sorted(folder.glob(pattern))

    if not files:
        raise FileNotFoundError(f"no {pattern} in {folder}")
    
    return files[-1]


def normalize_names(names: pd.DataFrame) -> pd.DataFrame:
    """Umbrella "rank,name" rows -> one normalized row per hostname (best rank kept)."""
    rows = []
    for rank, name in zip(names["rank"], names["name"]):
        try:
            n = normalize(name)
        except ValueError:
            continue
        rows.append({"rank": int(rank), **n.to_dict()})
        
    dataframe = pd.DataFrame(rows)
    return dataframe.sort_values("rank").drop_duplicates("hostname").reset_index(drop=True)


def select_subdomains(umbrella: pd.DataFrame, base: pd.DataFrame, per_domain: int) -> pd.DataFrame:
    """Picks legitimate subdomains of PhiUSIIL-legitimate domains (see module docstring)."""

    legit_regs = set(base.loc[base["is_phishing"] == 0, "registrable_domain"])
    phish_regs = set(base.loc[base["is_phishing"] == 1, "registrable_domain"])
    known_hosts = set(base["hostname"])

    candidates = umbrella[
        ~umbrella["is_ip"]
        & (umbrella["subdomain"] != "")
        & umbrella["registrable_domain"].isin(legit_regs)
        & ~umbrella["registrable_domain"].isin(phish_regs)
        & ~umbrella["hostname"].isin(known_hosts)
    ]
    chosen = candidates.sort_values("rank").groupby("registrable_domain").head(per_domain)
    out = chosen.assign(is_phishing=0, registrable_in_both_classes=False, source="umbrella")

    return out[COLUMNS].reset_index(drop=True)


def pct_with_subdomain(dataframe: pd.DataFrame, label: int) -> float:
    part = dataframe[dataframe["is_phishing"] == label]

    return round(100 * float((part["subdomain"].fillna("") != "").mean()), 2)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--base", type=Path, help="PhiUSIIL domain dataset (default: latest)")
    parser.add_argument("--umbrella", type=Path, help="Umbrella list CSV (default: latest)")
    parser.add_argument("--per-domain", type=int, default=5)
    parser.add_argument("--out-dir", type=Path, default=PROCESSED_DIR)
    parser.add_argument("--reports-dir", type=Path, default=REPORTS_DIR)
    args = parser.parse_args()

    base_path = args.base or latest("domains_ds*.csv", PROCESSED_DIR)
    umbrella_path = args.umbrella or latest("top-1m-*.csv", UMBRELLA_DIR)

    print(f"Base:     {base_path}")
    print(f"Umbrella: {umbrella_path}")

    base = pd.read_csv(base_path, keep_default_na=False)
    names = pd.read_csv(umbrella_path, header=None, names=["rank", "name"], dtype={"name": str})

    print("Normalizing Umbrella names ...")

    umbrella = normalize_names(names)
    added = select_subdomains(umbrella, base, args.per_domain)

    combined = pd.concat([base[COLUMNS], added], ignore_index=True)
    combined = combined.sort_values(["is_phishing", "hostname"]).reset_index(drop=True)

    stats = {
        "umbrella_names": int(len(names)),
        "umbrella_with_subdomain": int((umbrella["subdomain"] != "").sum()),
        "added_legitimate": int(len(added)),
        "added_registrable_domains": int(added["registrable_domain"].nunique()),
        "top_added_registrable_domains": {
            key: int(value) for key, value in added["registrable_domain"].value_counts().head(10).items()
        },
        "rows_before": int(len(base)),
        "rows_after": int(len(combined)),
        "legitimate_after": int((combined["is_phishing"] == 0).sum()),
        "phishing_after": int(combined["is_phishing"].sum()),
        "pct_phishing_after": round(100 * float(combined["is_phishing"].mean()), 2),
        "pct_legitimate_with_subdomain_before": pct_with_subdomain(base, 0),
        "pct_legitimate_with_subdomain_after": pct_with_subdomain(combined, 0),
        "pct_phishing_with_subdomain": pct_with_subdomain(combined, 1),
        "sample_added": added["hostname"].sample(min(15, len(added)), random_state=SEED).tolist(),
    }

    now = datetime.now(timezone.utc)
    version = now.strftime("ds%Y%m%d_%H%M%S")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    out_csv = args.out_dir / f"combined_{version}.csv"
    combined.to_csv(out_csv, index=False)

    metadata = {
        "version": version,
        "created_at": now.isoformat(timespec="seconds"),
        "parameters": {"per_domain": args.per_domain, "order": "Umbrella rank (most popular first)"},
        "base": {"file": base_path.name, "sha256": sha256(base_path)},
        "umbrella": {"file": umbrella_path.name, "sha256": sha256(umbrella_path)},
        "columns": COLUMNS,
        "counts": stats,
        "output": {"file": out_csv.name, "sha256": sha256(out_csv)},
    }
    (args.out_dir / f"combined_{version}.metadata.json").write_text(json.dumps(metadata, indent=2))
    args.reports_dir.mkdir(parents=True, exist_ok=True)
    (args.reports_dir / "02_umbrella.json").write_text(json.dumps(metadata, indent=2))

    print(f"OK: {stats['rows_after']:,} hostnames -> {out_csv}")
    
    for key, value in stats.items():
        if key not in ("top_added_registrable_domains", "sample_added"):
            print(f"    {key}: {value:,}")

    print(f"    top added domains: {stats['top_added_registrable_domains']}")
    print(f"    sample: {stats['sample_added']}")
    print(f"Saved: {args.reports_dir / '02_umbrella.json'}")


if __name__ == "__main__":
    main()
