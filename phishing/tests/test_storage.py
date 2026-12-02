"""Tests for the database reads and writes (need TEST_DATABASE_URL)."""

from datetime import datetime, timedelta, timezone

import pytest

from db import storage
from db.migrate import migrate


def _metadata(version, f1=0.75):
    return {
        "version": version,
        "created_at": "2026-12-01T10:00:00+00:00",
        "dataset": {"file": "combined.csv", "sha256": "abc"},
        "results": {"algorithm": "lightgbm",
                    "test": {"accuracy": 0.9, "precision": 0.89, "recall": 0.65,
                             "f1": f1, "roc_auc": 0.88},
                    "controls": {"passed": True}},
    }


@pytest.fixture()
def conn(db):
    migrate(db)
    return db


def test_register_is_idempotent(conn):
    assert storage.register_version(conn, _metadata("v20261201_100000")) is True
    assert storage.register_version(conn, _metadata("v20261201_100000")) is False


def test_activate_retires_the_previous_one(conn):
    for version in ("v20261201_100000", "v20261201_110000"):
        storage.register_version(conn, _metadata(version))
        
    storage.activate_version(conn, "v20261201_100000")
    storage.activate_version(conn, "v20261201_110000")
    assert storage.active_version(conn) == "v20261201_110000"
    status = dict(conn.execute("SELECT version, status FROM model_versions").fetchall())
    assert status["v20261201_100000"] == "retired"


def test_activate_unknown_version_fails(conn):
    with pytest.raises(ValueError):
        storage.activate_version(conn, "v19990101_000000")
    assert storage.active_version(conn) is None


def test_training_run_lifecycle(conn):
    run = storage.start_training_run(conn, "lightgbm", {"num_leaves": 31}, "combined.csv")
    storage.register_version(conn, _metadata("v20261201_100000"))
    storage.finish_training_run(conn, run, "rejected", "v20261201_100000",
                                "F1 on unseen data did not improve")
    status, reason, finished = conn.execute(
        "SELECT status, reason, finished_at FROM training_runs WHERE id = %s", (run,)
    ).fetchone()
    assert status == "rejected" and "did not improve" in reason and finished is not None


def test_save_predictions_skips_errors(conn):
    results = [
        {"input": "a.com", "hostname": "a.com", "registrable_domain": "a.com",
         "score": 0.1, "is_phishing": False},
        {"input": "no es", "error": "invalid domain"},
        {"input": "https://bad.xyz/x?token=secret", "hostname": "bad.xyz",
         "registrable_domain": "bad.xyz", "score": 0.97, "is_phishing": True},
    ]
    written = storage.save_predictions(conn, results, source="api", client="tests",
                                       model_version="v20261201_100000", threshold=0.5)
    assert written == 2
    stored = conn.execute("SELECT hostname FROM predictions ORDER BY hostname").fetchall()
    assert stored == [("a.com",), ("bad.xyz",)]  # never the full URL with its token
    assert storage.save_predictions(conn, [], source="api", client="tests",
                                    model_version="v20261201_100000", threshold=0.5) == 0


def test_late_labels_and_anticipation(conn):
    storage.save_predictions(
        conn, [{"hostname": "bad.xyz", "registrable_domain": "bad.xyz",
                "score": 0.97, "is_phishing": True}],
        source="stream", client="certstream", model_version="v20261201_100000", threshold=0.5)
    later = datetime.now(timezone.utc) + timedelta(hours=3)
    assert storage.add_late_labels(conn, [("bad.xyz", True, later)], "openphish") == 1
    assert storage.add_late_labels(conn, [("bad.xyz", True, later)], "openphish") == 0
    summary = storage.anticipation_summary(conn)
    assert summary["flagged_and_in_feed"] == 1 and summary["we_were_first"] == 1
    assert 2.9 < summary["median_lead_hours"] < 3.1
