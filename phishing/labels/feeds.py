"""Late labels from public phishing feeds (TFI stage 10).

Every run downloads the public feeds, keeps the valid public hostnames and
stores them in late_labels with the time we first saw them there:

  openphish          OpenPhish community feed (URLs)
  phishing_database  Phishing.Database, phishing-domains-ACTIVE.txt (domains)

Protection against false data (a broken or poisoned feed must not reach the
training set):
  - only valid public hostnames (the API's own check), no IP addresses;
  - never a domain whose registrable domain is in the Tranco top N: those are
    the platforms everybody uses, a feed listing them is wrong or abused;
  - a feed with fewer than MIN_ENTRIES valid hostnames is broken: skipped;
  - a run that would add more than max(MAX_NEW_FLOOR, MAX_NEW_FRACTION x what
    that source already has) is aborted for that source: a sudden flood is
    more likely an incident than a real wave;
  - the first load of a source must be explicit (--baseline) and is marked as
    such: those domains were published before we started watching.

The exit code is 1 if any source was skipped or aborted, so a CronJob shows it.

  python -m labels.feeds --baseline    # first load
  python -m labels.feeds               # periodic run
  python -m labels.feeds --dry-run     # download and count, write nothing
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import httpx
import psycopg

from core.urls import normalize
from db import storage
from service.predictor import check_hostname

FEEDS = {
    "openphish": "https://openphish.com/feed.txt",
    "phishing_database": "https://raw.githubusercontent.com/Phishing-Database/Phishing.Database/master/phishing-domains-ACTIVE.txt",
}
TRANCO_URL = "https://tranco-list.eu/top-1m.csv.zip"
MIN_ENTRIES = 50
MAX_NEW_FLOOR = 2000
MAX_NEW_FRACTION = 0.5
FAILED = {"download_failed", "too_few_entries", "needs_baseline", "flood_aborted"}
USER_AGENT = "phishing-detector-tfi (academic project)"


def hostnames(text: str) -> tuple[dict[str, str], int]:
    """Valid public hostnames in a feed -> their registrable domain, plus how many lines were rejected."""
    found: dict[str, str] = {}
    invalid = 0
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            n = normalize(line)
            if n.is_ip:
                raise ValueError("IP address, not a domain")
            check_hostname(n)
        except ValueError:
            invalid += 1
            continue
        found[n.hostname] = n.registrable_domain
    return found, invalid


def protected_domains(zip_bytes: bytes, top: int) -> set[str]:
    """Registrable domains of the first `top` rows of a Tranco list (rank,domain)."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        lines = archive.read(archive.namelist()[0]).decode().splitlines()[:top]
    protected = set()
    for line in lines:
        domain = line.partition(",")[2].strip()
        try:
            protected.add(normalize(domain).registrable_domain)
        except ValueError:
            continue
    return protected


def load_tranco(client: httpx.Client, top: int, cache_dir: Path) -> set[str]:
    """Downloads the Tranco list once a day into cache_dir."""
    path = cache_dir / f"tranco-top-1m-{datetime.now(timezone.utc):%Y%m%d}.csv.zip"
    if not path.exists():
        cache_dir.mkdir(parents=True, exist_ok=True)
        response = client.get(TRANCO_URL)
        response.raise_for_status()
        path.write_bytes(response.content)
    return protected_domains(path.read_bytes(), top)


def allowed_new(already: int) -> int:
    """Most new labels one run may add to a source that already has `already`."""
    return max(MAX_NEW_FLOOR, int(MAX_NEW_FRACTION * already))


def run(conn: psycopg.Connection, client: httpx.Client, protected: set[str],
        baseline: bool = False, dry_run: bool = False) -> dict:
    """One pass over every feed. Returns a report per source."""
    now = datetime.now(timezone.utc)
    report = {}
    for source, url in FEEDS.items():
        entry: dict = {}
        report[source] = entry
        try:
            response = client.get(url)
            response.raise_for_status()
        except httpx.HTTPError as error:
            entry.update(status="download_failed", error=str(error))
            continue
        found, invalid = hostnames(response.text)
        entry.update(valid=len(found), invalid=invalid)
        if len(found) < MIN_ENTRIES:
            entry["status"] = "too_few_entries"
            continue
        kept = {host for host, registrable in found.items() if registrable not in protected}
        entry["protected"] = len(found) - len(kept)
        existing = {row[0] for row in conn.execute(
            "SELECT hostname FROM late_labels WHERE source = %s", (source,))}
        new = kept - existing
        entry.update(already=len(existing), new=len(new))
        if not existing and not baseline:
            entry["status"] = "needs_baseline"
        elif existing and not baseline and len(new) > allowed_new(len(existing)):
            entry.update(status="flood_aborted", limit=allowed_new(len(existing)))
        elif dry_run:
            entry["status"] = "dry_run"
        else:
            entry["added"] = storage.add_late_labels(
                conn, ((host, True, now) for host in sorted(new)), source, baseline=baseline)
            entry["status"] = "ok"
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--baseline", action="store_true", help="first load: allowed, and marked as baseline")
    parser.add_argument("--dry-run", action="store_true", help="download and count, write nothing")
    parser.add_argument("--tranco-top", type=int, default=10_000, help="protected: the registrable domains of this top")
    parser.add_argument("--cache-dir", type=Path, default=Path(os.environ.get("FEEDS_CACHE_DIR", "/tmp/feeds")))
    args = parser.parse_args()

    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        sys.exit("DATABASE_URL is required")

    with httpx.Client(timeout=60, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client, \
            psycopg.connect(database_url) as conn:
        protected = load_tranco(client, args.tranco_top, args.cache_dir)
        report = run(conn, client, protected, baseline=args.baseline, dry_run=args.dry_run)

    print(json.dumps({"protected_domains": len(protected), "sources": report}, indent=2))
    if any(entry.get("status") in FAILED for entry in report.values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
