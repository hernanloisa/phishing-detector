"""Registrable domains of the Umbrella top-1M: the "known" domains the stream skips.

Running the model over the real Certificate Transparency stream (stage 5) flagged 58% of it: most certificates belong to machines of big, established
domains (aws.dev, azure.com, sfdc.net, cloudflarestorage.com ...) with hash-like names the model never saw as legitimate. The first layer looks for NEW domains,
so the consumer skips any hostname whose registrable domain is in this list.

Output: data/processed/known_domains.txt, one registrable domain per line (derived from Umbrella, so it stays out of git like the rest of data/).

Usage (from the phishing/ folder):
    python -m analysis.known_domains
"""

from __future__ import annotations

import argparse
from collections.abc import Iterable
from pathlib import Path

import pandas as pd

from analysis.add_umbrella import PROCESSED_DIR, UMBRELLA_DIR, latest
from core.urls import normalize
from service.predictor import check_hostname

DEFAULT_OUT = PROCESSED_DIR / "known_domains.txt"


def known_domains(names: Iterable[str]) -> set[str]:
    """Registrable domain of every valid, non-IP name."""
    known = set()
    for name in names:
        try:
            normalizedUrl = normalize(name)
            check_hostname(normalizedUrl)
        except ValueError:
            continue
        if not normalizedUrl.is_ip:
            known.add(normalizedUrl.registrable_domain)
    return known


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--umbrella", type=Path, help="Umbrella list CSV (default: latest)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    path = args.umbrella or latest("top-1m-*.csv", UMBRELLA_DIR)
    print(f"Umbrella: {path}")
    names = pd.read_csv(path, header=None, names=["rank", "name"], dtype={"name": str})
    known = known_domains(names["name"].dropna())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(sorted(known)) + "\n")
    print(f"{len(names):,} Umbrella names -> {len(known):,} registrable domains")
    print(f"Saved: {args.out}")


if __name__ == "__main__":
    main()
