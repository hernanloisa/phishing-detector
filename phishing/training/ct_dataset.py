"""Training dataset with the Certificate Transparency population (TFI stage 10).

The production model was trained on PhiUSIIL + Umbrella and flags ~42% of the
CT stream (docs/tfi/05, 09): a distribution shift. This adds to the base
dataset:

  positives  hostnames confirmed by the phishing feeds (late_labels)
  negatives  hostnames seen in the CT stream, never published by a feed

Stream negatives are biased by how the stream is stored: every flagged
domain is kept, but only a 1% sample of the rest. Taking only that sample
would hide exactly the legitimate domains the current model flags by mistake.
So negatives are drawn from both groups in the stream's measured mix
(--flagged-share, 0.42 in stage 9).

Conservative rules, so phishing does not enter as a negative:
  - a stream hostname whose registrable domain appears in any feed is excluded;
  - only hostnames seen more than --min-age-hours ago (feeds publish late);
  - feed labels observed after that cutoff are left out: they are the
    challenger's fresh test set and must not be trained on;
  - hostnames already in the base dataset keep their base label.
The additions are balanced (one CT negative per feed positive, at most
--max-per-class each) so the base dataset still weighs.

  python -m training.ct_dataset            # needs DATABASE_URL
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import psycopg

from core.dataset import COLUMNS, build
from core.urls import normalize
from training.train import PROCESSED_DIR, latest_dataset


def fetch(conn: psycopg.Connection, min_age_hours: int) -> tuple[list[str], list[str], list[str], datetime]:
    """Feed positives, stream hostnames the model flagged / did not flag (older than the cutoff), and the cutoff."""
    cutoff = conn.execute("SELECT now() - make_interval(hours => %s)", (min_age_hours,)).fetchone()[0]
    positives = [row[0] for row in conn.execute(
        "SELECT DISTINCT hostname FROM late_labels WHERE is_phishing AND observed_at < %s", (cutoff,))]
    stream = conn.execute(
        "SELECT hostname, bool_or(is_phishing) FROM predictions "
        "WHERE source = 'stream' AND checked_at < %s GROUP BY hostname", (cutoff,)).fetchall()
    flagged = [host for host, is_flagged in stream if is_flagged]
    clean = [host for host, is_flagged in stream if not is_flagged]
    return positives, flagged, clean, cutoff


def _registrable(host: str) -> str | None:
    try:
        return normalize(host).registrable_domain
    except ValueError:
        return None


def build_ct(base: pd.DataFrame, positives: list[str], flagged: list[str], clean: list[str],
             flagged_share: float = 0.42, max_per_class: int = 40_000, seed: int = 42) -> tuple[pd.DataFrame, dict]:
    """Base dataset + balanced CT additions. Returns (dataset, stats)."""
    rng = random.Random(seed)
    known = set(base["hostname"])
    phishing_hosts = set(positives)
    phishing_registrables = {r for r in map(_registrable, positives) if r}

    def usable_negatives(hosts: list[str]) -> list[str]:
        out = []
        for host in sorted(set(hosts) - phishing_hosts - known):
            registrable = _registrable(host)
            if registrable and registrable not in phishing_registrables:
                out.append(host)
        return out

    pos = sorted(phishing_hosts - known)
    flagged_ok, clean_ok = usable_negatives(flagged), usable_negatives(clean)

    # largest n that keeps the stream's mix with what is available
    limits = [max_per_class, len(pos)]
    if flagged_share > 0:
        limits.append(math.floor(len(flagged_ok) / flagged_share))
    if flagged_share < 1:
        limits.append(math.floor(len(clean_ok) / (1 - flagged_share)))
    n = max(0, min(limits))
    n_flagged = round(n * flagged_share)
    n_clean = n - n_flagged

    pos_sample = rng.sample(pos, n)
    neg_sample = rng.sample(flagged_ok, n_flagged) + rng.sample(clean_ok, n_clean)
    pos_df, _ = build(pd.Series(pos_sample, dtype=str), pd.Series([1] * len(pos_sample)), source="feeds")
    neg_df, _ = build(pd.Series(neg_sample, dtype=str), pd.Series([0] * len(neg_sample)), source="ct_stream")

    df = pd.concat([base[COLUMNS], pos_df[COLUMNS], neg_df[COLUMNS]], ignore_index=True)
    df = df.drop_duplicates(["hostname", "is_phishing"])
    contradictory = df.groupby("hostname")["is_phishing"].transform("nunique") > 1
    df = df[~contradictory].copy()
    df["registrable_in_both_classes"] = df.groupby("registrable_domain")["is_phishing"].transform("nunique") > 1

    stats = {
        "available": {"feed_positives": len(pos), "stream_flagged": len(flagged_ok), "stream_clean": len(clean_ok)},
        "added": {"feed_positives": len(pos_df), "stream_flagged": n_flagged, "stream_clean": n_clean},
        "dropped_contradictory": int(contradictory.sum()),
        "rows": {"base": int(len(base)), "total": int(len(df)),
                 "phishing": int(df["is_phishing"].sum()), "legitimate": int((df["is_phishing"] == 0).sum())},
    }
    return df.reset_index(drop=True), stats


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", type=Path, help="default: latest combined_ds*.csv")
    parser.add_argument("--flagged-share", type=float, default=0.42, help="share of the stream the current model flags")
    parser.add_argument("--max-per-class", type=int, default=40_000)
    parser.add_argument("--min-age-hours", type=int, default=24)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out-dir", type=Path, default=PROCESSED_DIR)
    args = parser.parse_args()

    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        sys.exit("DATABASE_URL is required")
    base_path = args.base or latest_dataset()
    base = pd.read_csv(base_path)

    with psycopg.connect(database_url) as conn:
        positives, flagged, clean, cutoff = fetch(conn, args.min_age_hours)
    dataset, stats = build_ct(base, positives, flagged, clean, args.flagged_share, args.max_per_class, args.seed)

    now = datetime.now(timezone.utc)
    out = args.out_dir / f"ct_ds{now:%Y%m%d_%H%M%S}.csv"
    dataset.to_csv(out, index=False)
    metadata = {
        "created_at": now.isoformat(), "file": out.name, "sha256": _sha256(out),
        "base": {"file": base_path.name, "sha256": _sha256(base_path)},
        "data_cutoff": cutoff.isoformat(),
        "params": {"flagged_share": args.flagged_share, "max_per_class": args.max_per_class,
                   "min_age_hours": args.min_age_hours, "seed": args.seed},
        **stats,
    }
    out.with_suffix(".metadata.json").write_text(json.dumps(metadata, indent=2))
    print(json.dumps(metadata, indent=2))


if __name__ == "__main__":
    main()
