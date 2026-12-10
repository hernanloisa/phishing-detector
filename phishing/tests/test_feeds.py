"""Stage 10: late labels from feeds, with the protections against false data."""
import io
import zipfile
from datetime import datetime, timezone

import httpx
import pytest

from db import storage
from db.migrate import migrate
from labels import feeds


@pytest.fixture()
def conn(db):
    """The fresh test schema, with the tables (same as test_storage.py)."""
    migrate(db)
    return db


def _client(texts: dict) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        for source, url in feeds.FEEDS.items():
            if str(request.url) == url:
                return httpx.Response(200, text=texts[source])
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


def _feed(n: int, prefix: str) -> str:
    return "\n".join(f"https://{prefix}{i}-login-verify.com/a" for i in range(n))


def test_hostnames_reads_urls_and_domains_and_counts_invalid():
    text = ("# comment\n\nhttps://login.paypa1-secure.com/x?y=1\nevil-bank-login.net\n"
            "not a domain\nhttp://192.168.0.1/a\nlocalhost\n")
    found, invalid = feeds.hostnames(text)
    assert set(found) == {"login.paypa1-secure.com", "evil-bank-login.net"}
    assert found["login.paypa1-secure.com"] == "paypa1-secure.com"
    assert invalid == 3


def test_protected_domains_takes_the_top_registrable_domains():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("top-1m.csv", "1,google.com\n2,www.facebook.com\n3,example.org\n")
    assert feeds.protected_domains(buffer.getvalue(), top=2) == {"google.com", "facebook.com"}


def test_allowed_new_has_a_floor_and_grows_with_the_source():
    assert feeds.allowed_new(0) == feeds.MAX_NEW_FLOOR
    assert feeds.allowed_new(100_000) == int(feeds.MAX_NEW_FRACTION * 100_000)


def test_a_broken_feed_is_skipped(conn):
    texts = {source: _feed(10, source) for source in feeds.FEEDS}
    report = feeds.run(conn, _client(texts), protected=set(), baseline=True)
    assert {entry["status"] for entry in report.values()} == {"too_few_entries"}


def test_the_first_load_must_be_a_baseline(conn):
    texts = {source: _feed(60, source) for source in feeds.FEEDS}
    report = feeds.run(conn, _client(texts), protected=set())
    assert {entry["status"] for entry in report.values()} == {"needs_baseline"}
    assert conn.execute("SELECT count(*) FROM late_labels").fetchone()[0] == 0


def test_baseline_then_incremental_with_protection(conn):
    texts = {"openphish": _feed(60, "a") + "\nhttps://accounts.google.com/signin",
             "phishing_database": _feed(60, "b")}
    report = feeds.run(conn, _client(texts), protected={"google.com"}, baseline=True)
    assert report["openphish"]["added"] == 60
    assert report["openphish"]["protected"] == 1

    texts["openphish"] += "\n" + "\n".join(f"new{i}-secure-login.com" for i in range(5))
    report = feeds.run(conn, _client(texts), protected={"google.com"})
    assert report["openphish"] == {**report["openphish"], "status": "ok", "added": 5}
    assert report["phishing_database"]["added"] == 0
    rows = conn.execute("SELECT baseline, count(*) FROM late_labels WHERE source = 'openphish' "
                      "GROUP BY baseline ORDER BY baseline").fetchall()
    assert rows == [(False, 5), (True, 60)]


def test_a_flood_is_aborted_and_nothing_is_written(conn, monkeypatch):
    monkeypatch.setattr(feeds, "MAX_NEW_FLOOR", 10)
    texts = {source: _feed(60, source) for source in feeds.FEEDS}
    feeds.run(conn, _client(texts), protected=set(), baseline=True)
    texts["openphish"] += "\n" + _feed(100, "flood")
    report = feeds.run(conn, _client(texts), protected=set())
    assert report["openphish"]["status"] == "flood_aborted"
    assert conn.execute("SELECT count(*) FROM late_labels WHERE source = 'openphish'").fetchone()[0] == 60


def test_dry_run_writes_nothing(conn):
    texts = {source: _feed(60, source) for source in feeds.FEEDS}
    report = feeds.run(conn, _client(texts), protected=set(), baseline=True, dry_run=True)
    assert {entry["status"] for entry in report.values()} == {"dry_run"}
    assert conn.execute("SELECT count(*) FROM late_labels").fetchone()[0] == 0


def test_anticipation_ignores_baseline_labels(conn):
    conn.execute("INSERT INTO predictions (source, client, model_version, hostname, registrable_domain, "
               "score, threshold, is_phishing) VALUES "
               "('stream', 'certstream', 'v1', 'x-login.com', 'x-login.com', 0.9, 0.5, true)")
    now = datetime.now(timezone.utc)
    storage.add_late_labels(conn, [("x-login.com", True, now)], "openphish", baseline=True)
    storage.add_late_labels(conn, [("x-login.com", True, now)], "phishing_database")
    assert conn.execute("SELECT source FROM anticipation").fetchall() == [("phishing_database",)]
