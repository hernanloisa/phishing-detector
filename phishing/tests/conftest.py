import sys
from pathlib import Path

# Lets the tests import "core" and "analysis" from the phishing/ folder.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import random

import pandas as pd
import pytest


@pytest.fixture(scope="session")
def registry_with_model(tmp_path_factory):
    """A throwaway registry with one small LightGBM version, for service tests."""
    from core.dataset import build
    from training.registry import save_version
    from training.train import train

    rnd = random.Random(0)
    words = ["shop", "news", "music", "travel", "school", "garden", "cars", "books"]
    urls, labels = [], []
    for i in range(300):
        urls.append(f"https://www.{rnd.choice(words)}{i}.com")
        labels.append(0)
        urls.append(f"http://secure-login{i}.paypal-verify{rnd.randint(0, 9999)}.xyz/a")
        labels.append(1)

    dataframe, _ = build(pd.Series(urls), pd.Series(labels), source="test")

    folder = tmp_path_factory.mktemp("service")
    dataset = folder / "dataset.csv"
    dataframe.to_csv(dataset, index=False)
    model, results = train(dataframe, "lightgbm", {"n_estimators": 20})
    registry = folder / "registry"
    metadata = save_version(model, results, dataset, registry=registry, reports_dir=None)
    
    return registry, metadata["version"]


@pytest.fixture()
def db():
    """A connection to a fresh, empty schema of the test PostgreSQL.

    Needs TEST_DATABASE_URL (the local Compose database, or the service container in CI). Without it the database tests are skipped.
    """
    import os
    import uuid

    psycopg = pytest.importorskip("psycopg")
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
        
    schema = f"test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(f"CREATE SCHEMA {schema}")
        try:
            with psycopg.connect(url, options=f"-c search_path={schema}") as conn:
                yield conn
        finally:
            admin.execute(f"DROP SCHEMA {schema} CASCADE")


@pytest.fixture()
def db_url(db):
    """Connection string to a fresh schema that already has the tables."""
    import os

    from psycopg.conninfo import make_conninfo

    from db.migrate import migrate

    migrate(db)
    schema = db.execute("SELECT current_schema()").fetchone()[0]
    return make_conninfo(os.environ["TEST_DATABASE_URL"], options=f"-c search_path={schema}")
