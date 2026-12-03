"""Tests for the DNS enrichment (a fake resolver; the database ones need TEST_DATABASE_URL)."""

import asyncio

from db import storage
from db.migrate import migrate
from stream.enrich import enrich_batch, enrich_one

ANSWERS = {("up.bad.xyz", "A"): True, ("up.bad.xyz", "AAAA"): False, ("bad.xyz", "MX"): True,
           ("parked.xyz", "A"): False, ("parked.xyz", "AAAA"): False, ("parked.xyz", "MX"): False}


async def fake_lookup(name, record):
    return ANSWERS.get((name, record))  # None = the DNS query failed


def test_enrich_one_combines_the_answers():
    assert asyncio.run(enrich_one("up.bad.xyz", "bad.xyz", fake_lookup)) == (True, True)
    assert asyncio.run(enrich_one("parked.xyz", "parked.xyz", fake_lookup)) == (False, False)
    assert asyncio.run(enrich_one("unknown.xyz", "unknown.xyz", fake_lookup)) == (None, None)


def _flag(conn, hostname, registrable, is_phishing=True):
    storage.save_predictions(
        conn, [{"hostname": hostname, "registrable_domain": registrable,
                "score": 0.99 if is_phishing else 0.1, "is_phishing": is_phishing}],
        source="stream", client="certstream", model_version="v20261201_100000", threshold=0.5)


def test_enrich_batch_updates_only_flagged_rows(db):
    migrate(db)
    _flag(db, "up.bad.xyz", "bad.xyz")
    _flag(db, "parked.xyz", "parked.xyz")
    _flag(db, "fine.com", "fine.com", is_phishing=False)
    done = asyncio.run(enrich_batch(db, batch=10, rate=1000, lookup=fake_lookup))
    assert done == 2
    rows = dict((hostname, (resolves, has_mx)) for hostname, resolves, has_mx in db.execute(
        "SELECT hostname, resolves, has_mx FROM predictions").fetchall())
    assert rows == {"up.bad.xyz": (True, True), "parked.xyz": (False, False),
                    "fine.com": (None, None)}
    assert asyncio.run(enrich_batch(db, batch=10, rate=1000, lookup=fake_lookup)) == 0
