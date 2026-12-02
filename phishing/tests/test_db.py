"""Tests for the database schema and its migration (need TEST_DATABASE_URL)."""

import psycopg
import pytest

from db.migrate import migrate, tables


def test_migrate_creates_tables_and_is_idempotent(db):
    migrate(db)
    migrate(db)  # a second run must change nothing and not fail
    assert tables(db) == ["anticipation", "late_labels", "model_versions", "predictions", "training_runs"]


def _version(db, version, status="candidate"):
    db.execute(
        "INSERT INTO model_versions (version, created_at, algorithm, dataset_file, "
        "dataset_sha256, test_metrics, controls_passed, status) "
        "VALUES (%s, now(), 'lightgbm', 'd.csv', 'abc', '{}', true, %s)",
        (version, status),
    )


def test_only_one_active_version(db):
    migrate(db)
    _version(db, "v20261201_100000", "active")
    with pytest.raises(psycopg.errors.UniqueViolation):
        _version(db, "v20261201_110000", "active")


def test_version_name_and_score_are_checked(db):
    migrate(db)
    with pytest.raises(psycopg.errors.CheckViolation):
        _version(db, "latest")
    db.rollback()
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute(
            "INSERT INTO predictions (source, client, model_version, hostname, "
            "registrable_domain, score, threshold, is_phishing) "
            "VALUES ('api', 'tests', 'v20261201_100000', 'a.com', 'a.com', 1.5, 0.5, true)"
        )


def test_anticipation_view(db):
    migrate(db)
    db.execute(
        "INSERT INTO predictions (checked_at, source, client, model_version, hostname, "
        "registrable_domain, score, threshold, is_phishing) VALUES "
        "('2026-12-01 10:00+00', 'stream', 'certstream', 'v20261201_100000', "
        " 'bad.xyz', 'bad.xyz', 0.97, 0.5, true)"
    )
    db.execute(
        "INSERT INTO late_labels (hostname, is_phishing, source, observed_at) "
        "VALUES ('bad.xyz', true, 'openphish', '2026-12-01 16:00+00')"
    )
    lead = db.execute("SELECT lead_time FROM anticipation WHERE hostname = 'bad.xyz'").fetchone()[0]
    assert lead.total_seconds() == 6 * 3600  # flagged six hours before the feed
