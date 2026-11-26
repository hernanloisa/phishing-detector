"""Exploration of PhiUSIIL: how each class looks and how its URLs are written.

This script describes the dataset per class:
  - size, URL length, scheme, "www", path, query, IP hosts, subdomains
  - share of each class written exactly as https://www.domain
  - unique hostnames and registrable domains, duplicates, domains in both classes
  - most frequent public suffixes and a few (defanged) sample URLs

Output: docs/tfi/reportes/01_exploracion.json

Usage (from the phishing/ folder):
    python -m analysis.explore
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np
import pandas as pd

from core.urls import normalize

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CSV = REPO_ROOT / "data" / "raw" / "PhiUSIIL_Phishing_URL_Dataset.csv"
REPORTS_DIR = REPO_ROOT / "docs" / "tfi" / "reportes"
SEED = 42

_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://")
_WWW = re.compile(r"^www\d*\.", re.IGNORECASE)
_HTTPS_WWW_ONLY = re.compile(r"^https://www\.[^/?#]+/?$", re.IGNORECASE)


def url_format(raw: str) -> dict:
    """How the original URL is written (scheme, www, path, query).

    These traits are NOT model features: they are used to measure the dataset
    bias, i.e. how much of the class can be guessed from the writing alone.
    """
    text = raw.strip()
    has_scheme = bool(_SCHEME.match(text))
    try:
        parsed = urlsplit(text if has_scheme else "http://" + text)
        host, path, query = parsed.hostname or "", parsed.path or "", parsed.query
    except ValueError:
        host, path, query = "", "", ""
    return {
        "is_https": text.lower().startswith("https://"),
        "has_www": bool(_WWW.match(host)),
        "has_path": path not in ("", "/"),
        "has_query": bool(query),
        "path_depth": len([p for p in path.split("/") if p]),
        "url_length": len(text),
        "https_www_only": bool(_HTTPS_WWW_ONLY.match(text)),
    }


def _normalized_fields(raw: str) -> dict:
    try:
        n = normalize(raw)
    except ValueError:
        return {"hostname": None, "registrable": None, "suffix": None,
                "is_ip": False, "n_subdomains": 0}
    return {
        "hostname": n.hostname,
        "registrable": n.registrable_domain,
        "suffix": n.suffix,
        "is_ip": n.is_ip,
        "n_subdomains": len(n.subdomain.split(".")) if n.subdomain else 0,
    }


def load(csv: Path) -> pd.DataFrame:
    """Reads URL and label, and adds the format and normalized-domain columns."""
    dataframe = pd.read_csv(csv, encoding="utf-8-sig", usecols=["URL", "label"], low_memory=False)
    dataframe["URL"] = dataframe["URL"].astype(str)
    # PhiUSIIL: 1 = legitimate, 0 = phishing. Flipped so that 1 is the class of interest.
    dataframe["is_phishing"] = 1 - dataframe["label"].astype(int)
    dataframe["class"] = np.where(dataframe["is_phishing"] == 1, "phishing", "legitimate")
    fmt = pd.DataFrame([url_format(u) for u in dataframe["URL"]], index=dataframe.index)
    dom = pd.DataFrame([_normalized_fields(u) for u in dataframe["URL"]], index=dataframe.index)
    return pd.concat([dataframe, fmt, dom], axis=1)


def defang(url: str) -> str:
    """Makes a URL non-clickable when shown in a report (hxxp, [.])."""
    return re.sub(r"^http", "hxxp", url, flags=re.IGNORECASE).replace(".", "[.]")


def pct(series: pd.Series) -> float:
    return round(100 * float(series.mean()), 2)


def describe_by_class(dataframe: pd.DataFrame) -> dict:
    out = {}
    for name, group in dataframe.groupby("class"):
        out[name] = {
            "rows": int(len(group)),
            "url_length_median": float(group["url_length"].median()),
            "url_length_p95": float(group["url_length"].quantile(0.95)),
            "pct_https": pct(group["is_https"]),
            "pct_www": pct(group["has_www"]),
            "pct_path": pct(group["has_path"]),
            "pct_query": pct(group["has_query"]),
            "pct_ip_host": pct(group["is_ip"]),
            "pct_https_www_only": pct(group["https_www_only"]),
            "mean_subdomains": round(float(group["n_subdomains"].mean()), 3),
            "unique_hostnames": int(group["hostname"].nunique()),
            "unique_registrable_domains": int(group["registrable"].nunique()),
            "unparseable_urls": int(group["hostname"].isna().sum()),
            "top_suffixes": {key: int(value) for key, value in group["suffix"].value_counts().head(10).items()},
        }

    return out


def domain_analysis(dataframe: pd.DataFrame) -> dict:
    """Duplicates and domains that appear with both labels."""
    valid = dataframe.dropna(subset=["hostname"])
    by_host = valid.groupby("hostname")["is_phishing"].agg(["nunique", "size"])
    by_reg = valid.groupby("registrable")["is_phishing"].nunique()
    both = by_reg[by_reg > 1].index

    return {
        "unique_hostnames": int(len(by_host)),
        "rows_with_repeated_hostname": int((by_host["size"] - 1).sum()),
        "hostnames_in_both_classes": int((by_host["nunique"] > 1).sum()),
        "registrable_domains_in_both_classes": int(len(both)),
        "examples_registrable_in_both_classes": [defang(d) for d in list(both[:10])],
    }



def samples(dataframe: pd.DataFrame, n: int = 8) -> dict:
    return {
        name: [defang(u) for u in group["URL"].sample(min(n, len(group)), random_state=SEED)]
        for name, group in dataframe.groupby("class")
    }


def print_summary(stats: dict) -> None:
    rows = [
        ("rows", "Rows"),
        ("pct_https", "% HTTPS"),
        ("pct_www", "% starts with www"),
        ("pct_path", "% has a path"),
        ("pct_query", "% has a query"),
        ("pct_ip_host", "% IP as host"),
        ("pct_https_www_only", "% exactly https://www.domain"),
        ("url_length_median", "URL length (median)"),
        ("mean_subdomains", "Subdomains (mean)"),
    ]
    legit, phish = stats["legitimate"], stats["phishing"]
    print(f"{'':32}{'legitimate':>14}{'phishing':>14}")

    for key, label in rows:
        print(f"{label:32}{legit[key]:>14,}{phish[key]:>14,}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--out-dir", type=Path, default=REPORTS_DIR)
    args = parser.parse_args()

    print(f"Reading {args.csv} ...")
    df = load(args.csv)

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_file": args.csv.name,
        "rows": int(len(df)),
        "by_class": describe_by_class(df),
        "domains": domain_analysis(df),
        "samples": samples(df),
    }

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out = args.out_dir / "01_exploracion.json"
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=False))

    print_summary(summary["by_class"])
    print()

    for key, value in summary["domains"].items():
        print(f"{key}: {value}")
        
    print(f"\nSaved: {out}")


if __name__ == "__main__":
    main()
