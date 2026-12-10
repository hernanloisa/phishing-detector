"""Stage 10: dataset with the Certificate Transparency population."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from core.dataset import build
from db.migrate import migrate
from training import ct_dataset


def _base() -> pd.DataFrame:
    urls = ["https://shop.example.com", "https://news.example.org", "http://paypal-verify-login.xyz/a"]
    df, _ = build(pd.Series(urls), pd.Series([0, 0, 1]), source="base")
    return df


def test_mix_balance_and_exclusions():
    positives = [f"secure{i}-login-verify.com" for i in range(100)] + ["evil.badhost.net"]
    flagged = [f"cloud{i}.example-app.io" for i in range(100)]
    clean = [f"site{i}.my-blog.net" for i in range(100)] + ["mail.badhost.net", "shop.example.com"]
    df, stats = ct_dataset.build_ct(_base(), positives, flagged, clean, flagged_share=0.4, max_per_class=50)

    assert stats["added"] == {"feed_positives": 50, "stream_flagged": 20, "stream_clean": 30}
    hosts = set(df["hostname"])
    assert "mail.badhost.net" not in hosts                  # registrable domain published by a feed
    assert df.loc[df["hostname"] == "shop.example.com", "source"].tolist() == ["base"]   # base label kept
    assert stats["rows"]["total"] == 3 + 50 + 50


def test_the_scarcest_group_limits_the_size():
    positives = [f"secure{i}-login-verify.com" for i in range(100)]
    flagged = [f"cloud{i}.example-app.io" for i in range(100)]
    clean = [f"site{i}.my-blog.net" for i in range(6)]        # only 6 clean hosts
    _, stats = ct_dataset.build_ct(_base(), positives, flagged, clean, flagged_share=0.4, max_per_class=50)
    assert stats["added"] == {"feed_positives": 10, "stream_flagged": 4, "stream_clean": 6}


def test_same_seed_same_dataset():
    args = (_base(), [f"p{i}-login.com" for i in range(30)], [f"f{i}.app.io" for i in range(30)],
            [f"c{i}.blog.net" for i in range(30)])
    first, _ = ct_dataset.build_ct(*args, max_per_class=10, seed=7)
    second, _ = ct_dataset.build_ct(*args, max_per_class=10, seed=7)
    pd.testing.assert_frame_equal(first, second)


@pytest.fixture()
def conn(db):
    migrate(db)
    return db


def test_fetch_respects_the_age_cutoff(conn):
    old = datetime.now(timezone.utc) - timedelta(hours=48)
    rows = [("old-flagged.com", True, old), ("old-clean.com", False, old),
            ("new-clean.com", False, datetime.now(timezone.utc))]
    for host, flagged, checked_at in rows:
        conn.execute("INSERT INTO predictions (checked_at, source, client, model_version, hostname, "
                     "registrable_domain, score, threshold, is_phishing) "
                     "VALUES (%s, 'stream', 'certstream', 'v1', %s, %s, 0.5, 0.5, %s)",
                     (checked_at, host, host, flagged))
    conn.execute("INSERT INTO late_labels (hostname, is_phishing, source, observed_at) "
                 "VALUES ('bad-login.com', true, 'openphish', now() - interval '48 hours'), "
                 "('fresh-login.com', true, 'openphish', now())")   # fresh: left out
    positives, flagged, clean, _ = ct_dataset.fetch(conn, min_age_hours=24)
    assert positives == ["bad-login.com"]
    assert flagged == ["old-flagged.com"]
    assert clean == ["old-clean.com"]
