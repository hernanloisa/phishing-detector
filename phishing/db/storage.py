"""Reads and writes of the phishing service in PostgreSQL.

Every function receives an open psycopg connection: who opens it (the API's pool, a script, a test) is not this module's business. Each function commits
its own work, so a failure leaves nothing half written.

  register_version / activate_version / active_version   model_versions
  start_training_run / finish_training_run               training_runs
  save_predictions                                       predictions
  add_late_labels / anticipation_summary                 late_labels + view

Command line (from the phishing/ folder, with DATABASE_URL set):
    python -m db.storage register-all          # every version of registry/
    python -m db.storage activate v20261130_211552
    python -m db.storage summary
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from db.migrate import database_url
from training.registry import REGISTRY_DIR, list_versions, load_metadata

TEST_METRICS = ("accuracy", "precision", "recall", "f1", "roc_auc")


# ---- model_versions ------
def register_version(conn: psycopg.Connection, metadata: dict) -> bool:
    """Copies a registry version (its metadata.json) into model_versions.

    Returns False if it was already registered: the registry never changes a version, so there is nothing to update.
    """
    results = metadata["results"]
    with conn.transaction():
        cur = conn.execute(
            "INSERT INTO model_versions (version, created_at, algorithm, dataset_file, "
            "dataset_sha256, test_metrics, controls_passed) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (version) DO NOTHING",
            (metadata["version"], metadata["created_at"], results["algorithm"],
             metadata["dataset"]["file"], metadata["dataset"]["sha256"],
             Jsonb({metric: results["test"].get(metric) for metric in TEST_METRICS}),
             results["controls"]["passed"]),
        )
    return cur.rowcount == 1


def activate_version(conn: psycopg.Connection, version: str) -> None:
    """Marks `version` as the active one and retires the previous active."""
    with conn.transaction():
        found = conn.execute("SELECT status FROM model_versions WHERE version = %s",
                             (version,)).fetchone()
        if found is None:
            raise ValueError(f"version {version} is not registered")
        conn.execute("UPDATE model_versions SET status = 'retired' "
                     "WHERE status = 'active' AND version <> %s", (version,))
        conn.execute("UPDATE model_versions SET status = 'active', promoted_at = now() "
                     "WHERE version = %s AND status <> 'active'", (version,))


def active_version(conn: psycopg.Connection) -> str | None:
    row = conn.execute("SELECT version FROM model_versions WHERE status = 'active'").fetchone()
    return row[0] if row else None


# ---- training_runs ----------------------------------------------------------

def start_training_run(conn: psycopg.Connection, algorithm: str, params: dict,
                       dataset_file: str | None) -> int:
    with conn.transaction():
        return conn.execute(
            "INSERT INTO training_runs (algorithm, params, dataset_file) "
            "VALUES (%s, %s, %s) RETURNING id",
            (algorithm, Jsonb(params), dataset_file),
        ).fetchone()[0]


def finish_training_run(conn: psycopg.Connection, run_id: int, status: str,
                        version: str | None = None, reason: str | None = None) -> None:
    """status: promoted, rejected or failed. `reason` says why (kept for the report)."""
    with conn.transaction():
        conn.execute(
            "UPDATE training_runs SET finished_at = now(), status = %s, version = %s, "
            "reason = %s WHERE id = %s",
            (status, version, reason, run_id),
        )


# ---- predictions ---

def save_predictions(conn: psycopg.Connection, results: list[dict], *, source: str,
                     client: str, model_version: str, threshold: float) -> int:
    """Stores the scored results of one batch (the ones with an error are skipped).

    Uses COPY: one round trip for the whole batch, much faster than one INSERT per domain. Returns how many rows were written.
    """
    rows = [(source, client, model_version, result["hostname"], result["registrable_domain"],
             result["score"], threshold, result["is_phishing"])
            for result in results if "score" in result]
    
    if not rows:
        return 0
    
    with conn.transaction(), conn.cursor() as cur:
        with cur.copy("COPY predictions (source, client, model_version, hostname, "
                      "registrable_domain, score, threshold, is_phishing) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)

    return len(rows)


# ---- late labels and anticipation -------------------------------------------

def add_late_labels(conn: psycopg.Connection, labels: Iterable[tuple[str, bool, datetime]],
                    source: str, baseline: bool = False) -> int:
    """labels: (hostname, is_phishing, observed_at). Repeated ones are ignored.

    baseline=True marks a first load (stage 10): the anticipation view skips it.

    Returns how many were new.
    """
    rows = [(hostname, is_phishing, source, observed_at, baseline)
            for hostname, is_phishing, observed_at in labels]
    if not rows:
        return 0
    count = "SELECT count(*) FROM late_labels WHERE source = %s"
    with conn.transaction(), conn.cursor() as cur:
        before = cur.execute(count, (source,)).fetchone()[0]
        # executemany (pipelined): a feed can bring hundreds of thousands of rows
        cur.executemany(
            "INSERT INTO late_labels (hostname, is_phishing, source, observed_at, baseline) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (hostname, source) DO NOTHING",
            rows,
        )
        # cur.rowcount after executemany is not reliable across psycopg/libpq builds
        # (it said 0 for 272 real inserts in the cluster): count instead.
        added = cur.execute(count, (source,)).fetchone()[0] - before

    return added


def anticipation_summary(conn: psycopg.Connection) -> dict:
    """Phishing domains that a feed published and we had scored as phishing."""
    row = conn.execute(
        "SELECT count(*), "
        "       count(*) FILTER (WHERE lead_time > interval '0'), "
        "       percentile_cont(0.5) WITHIN GROUP "
        "           (ORDER BY extract(epoch FROM lead_time)) / 3600 "
        "FROM anticipation"
    ).fetchone()

    total, ahead, median_hours = row
    return {
        "flagged_and_in_feed": total,
        "we_were_first": ahead,
        "median_lead_hours": round(median_hours, 2) if median_hours is not None else None,
    }


# ---- command line -------

def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("register-all", help="register every version found in the registry")
    activate = sub.add_parser("activate", help="mark one registered version as active")
    activate.add_argument("version")
    sub.add_parser("summary", help="versions, predictions and anticipation")
    parser.add_argument("--registry", type=Path, default=REGISTRY_DIR)
    args = parser.parse_args()

    with psycopg.connect(database_url()) as conn:
        if args.command == "register-all":
            for version in list_versions(args.registry):
                new = register_version(conn, load_metadata(version, args.registry))
                print(f"{version}: {'registered' if new else 'already registered'}")

        elif args.command == "activate":
            activate_version(conn, args.version)
            print(f"active version: {active_version(conn)}")
        else:
            versions = conn.execute(
                "SELECT version, algorithm, status, test_metrics->>'f1' "
                "FROM model_versions ORDER BY version").fetchall()
            for version, algorithm, status, f1 in versions:
                print(f"{version}  {algorithm:14} {status:10} F1 {f1}")
                
            count = conn.execute("SELECT count(*) FROM predictions").fetchone()[0]
            print(f"predictions stored: {count:,}")
            print(f"anticipation: {json.dumps(anticipation_summary(conn))}")


if __name__ == "__main__":
    main()
