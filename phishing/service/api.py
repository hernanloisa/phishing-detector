"""HTTP API of the phishing domain checker (adapted from the template's model/serve.py).

Endpoints:
  POST /v1/check     {"domains": ["login-paypal.xyz", ...], "threshold": 0.5}
                     -> one result per domain, in order: score (probability of phishing), verdict, normalized hostname, or an error
  GET  /v1/versions  active model version and the versions in the registry (both /v1 endpoints need the header X-API-Key)
  GET  /healthz      200 once the model is loaded, 503 before (readiness probe)
  GET  /metrics      Prometheus exposition format
  GET  /             short help

Configuration (environment variables, nothing hardcoded):
  MODEL_VERSION      required, explicit version such as v20261130_211552
  REGISTRY_DIR       folder with the model versions (default: repo/registry)
  DEFAULT_THRESHOLD  verdict threshold when the request does not send one (0.5)
  MAX_BATCH          most domains per request (1000)
  API_KEYS           "client=key,client=key" (a Kubernetes Secret, see service/access.py)
  RATE_LIMIT_PER_MINUTE  domains per minute per client and replica (60000)
  DATABASE_URL       PostgreSQL where every scored domain is stored (a Secret); empty = do not store (local development)
  DB_TIMEOUT         seconds to wait for a database connection (2)
  STREAM_SAMPLE_RATE share of the stream's NOT flagged domains that is stored
                     too (0.01): a random sample of the real CT population
  PORT               8080

The model is loaded once, at startup. If it cannot be loaded the process stays up with /healthz in 503 and the cause in the log, so Kubernetes does not send
it traffic and the reason is visible (same pattern as the template).

The database never takes the service down. Predictions are written after the response is sent (a background task), so the client does not wait for the
database; if the write fails it is counted in phishing_db_writes_total {result="error"} and logged, and the API keeps answering. /healthz does not
look at the database either: if it did, a database outage would take every replica out of the load balancer.

Usage (from the phishing/ folder):
    MODEL_VERSION=<registry version> API_KEYS=<client>=<key> python -m service.api
"""

from __future__ import annotations

import os
import random
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Response
from fastapi.security import APIKeyHeader
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from db.storage import save_predictions
from service.access import RateLimiter, client_for, parse_api_keys
from service.predictor import Predictor
from training.registry import REGISTRY_DIR, list_versions

MAX_DOMAIN_LENGTH = 2048  # a whole URL may be sent; normalize() keeps the hostname

REQUESTS = Counter("phishing_requests_total", "Requests to /v1/check by client and status", ["client", "status"])
CHECKS = Counter("phishing_checks_total", "Domains checked, by result", ["result"])
REQUEST_SECONDS = Histogram("phishing_check_request_seconds", "Latency of POST /v1/check, whole batch")
BATCH_SIZE = Histogram("phishing_check_batch_size", "Domains per request", buckets=[1, 5, 10, 50, 100, 500, 1000])
SCORES = Histogram("phishing_score", "Scores served (to watch for drift)", buckets=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0])
MODEL_INFO = Gauge("phishing_model_info", "Model version being served", ["version"])
DB_WRITES = Counter("phishing_db_writes_total", "Batches written to PostgreSQL", ["result"])
DB_ENABLED = Gauge("phishing_db_enabled", "1 if predictions are being stored")

# Declared as a security scheme so /docs shows the "Authorize" button.
API_KEY_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)

class CheckRequest(BaseModel):
    domains: list[str] = Field(min_length=1, description="domains or URLs to check")
    threshold: float | None = Field(default=None, ge=0.0, le=1.0,
                                    description="verdict threshold; the server default if absent")
    source: Literal["api", "stream"] = Field(
        default="api",
        description='"stream" for the Certificate Transparency consumer: only the '
                    "domains flagged as phishing are stored")


def pool_conninfo(database_url: str, timeout: float) -> str:
    """Adds short timeouts to DATABASE_URL, keeping any options it already has.

    A slow database must not hold the API's threads: connecting gives up after `timeout` seconds and any statement after 5 seconds.
    """
    options = conninfo_to_dict(database_url).get("options", "")
    return make_conninfo(database_url, connect_timeout=max(1, int(timeout)),
                         options=f"{options} -c statement_timeout=5000".strip())


def create_app(version: str | None = None, registry: Path | None = None,
               default_threshold: float | None = None, max_batch: int | None = None,
               api_keys: dict[str, str] | None = None,
               rate_limit_per_minute: int | None = None,
               database_url: str | None = None, db_timeout: float | None = None,
               stream_sample_rate: float | None = None) -> FastAPI:
    """Builds the app. Arguments override the environment (used by the tests)."""
    version = version or os.environ.get("MODEL_VERSION")
    registry = Path(registry or os.environ.get("REGISTRY_DIR", REGISTRY_DIR))

    default_threshold = (default_threshold if default_threshold is not None
                         else float(os.environ.get("DEFAULT_THRESHOLD", "0.5")))
    
    max_batch = max_batch or int(os.environ.get("MAX_BATCH", "1000"))
    keys = api_keys if api_keys is not None else parse_api_keys(os.environ.get("API_KEYS"))
    per_minute = rate_limit_per_minute or int(os.environ.get("RATE_LIMIT_PER_MINUTE", "60000"))
    if per_minute < max_batch:
        raise ValueError("RATE_LIMIT_PER_MINUTE must allow at least one full batch (MAX_BATCH)")
    
    limiter = RateLimiter(per_minute)
    database_url = (database_url if database_url is not None
                    else os.environ.get("DATABASE_URL", ""))
    
    db_timeout = db_timeout or float(os.environ.get("DB_TIMEOUT", "2"))
    stream_sample_rate = (stream_sample_rate if stream_sample_rate is not None
                          else float(os.environ.get("STREAM_SAMPLE_RATE", "0.01")))
    state: dict = {"predictor": None, "pool": None}

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            state["predictor"] = Predictor.load(version, registry)
            MODEL_INFO.labels(version=version).set(1)
            print(f"model {version} loaded from {registry}", flush=True)

            if not keys:
                print("no API_KEYS configured: every /v1 request will get 401", flush=True)

        except Exception as exc:  # keep /healthz in 503 so the cause is visible
            print(f"model not loaded: {exc}", flush=True)

        if database_url:
            # open(wait=False): start even if the database is down; the pool keeps trying in the background.
            state["pool"] = ConnectionPool(
                pool_conninfo(database_url, db_timeout), min_size=1, max_size=4,
                timeout=db_timeout, open=False,
            )
            state["pool"].open(wait=False)
            DB_ENABLED.set(1)
            print("predictions will be stored in PostgreSQL", flush=True)
        else:
            DB_ENABLED.set(0)
            print("no DATABASE_URL: predictions are not stored", flush=True)
        yield
        if state["pool"] is not None:
            state["pool"].close()

    app = FastAPI(title="phishing-domain-checker", version="1.0.0", lifespan=lifespan)

    def predictor() -> Predictor:
        if state["predictor"] is None:
            raise HTTPException(503, "model not loaded yet, check /healthz and the logs")
        return state["predictor"]

    def authenticate(x_api_key: str | None = Depends(API_KEY_HEADER)) -> str:
        client = client_for(x_api_key, keys)

        if client is None:
            REQUESTS.labels(client="unknown", status="401").inc()
            raise HTTPException(401, "missing or invalid X-API-Key", headers={"WWW-Authenticate": "ApiKey"})
        
        return client

    def store(results: list[dict], client: str, version: str, threshold: float,
              source: str) -> None:
        """Runs after the response is sent. Never raises: the client already has its answer.

        The stream sends ~1,000 new domains per second: storing all of them
        would be tens of GB a day, so for source "stream" only the flagged ones
        (anticipation) and a small random sample of the rest are kept.
        """
        if source == "stream":
            # Flagged ones always; of the rest, a random sample: the scores of
            # the real CT population, needed to evaluate and retrain (stage 10).
            # Each sampled row stands for 1 / STREAM_SAMPLE_RATE domains.
            results = [r for r in results if r.get("is_phishing")
                       or ("score" in r and random.random() < stream_sample_rate)]
            if not results:
                return
        try:
            with state["pool"].connection() as conn:
                save_predictions(conn, results, source=source, client=client,
                                 model_version=version, threshold=threshold)
            DB_WRITES.labels(result="ok").inc()
        except Exception as exc:
            DB_WRITES.labels(result="error").inc()
            print(f"predictions not stored: {type(exc).__name__}: {exc}", flush=True)

    @app.get("/")
    def index() -> dict:
        return {
            "service": "phishing-domain-checker",
            "endpoints": ["POST /v1/check", "GET /v1/versions", "GET /healthz",
                          "GET /metrics", "GET /docs"],
            "example": {"domains": ["galicia-seguridad-login.xyz", "mail.google.com"]},
        }

    @app.get("/healthz")
    def healthz() -> Response:
        if state["predictor"] is None:
            return Response('{"status":"loading"}', status_code=503,media_type="application/json")
        
        return Response(f'{{"status":"ok","model_version":"{version}"}}', media_type="application/json")

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/v1/versions")
    def versions(_: str = Depends(authenticate)) -> dict:
        return {"active": predictor().info(), "available": list_versions(registry)}

    @app.post("/v1/check")
    def check(request: CheckRequest, background: BackgroundTasks,
              client: str = Depends(authenticate)) -> dict:
        
        if len(request.domains) > max_batch:
            raise HTTPException(413, f"at most {max_batch} domains per request")
        
        too_long = [i for i, d in enumerate(request.domains) if len(d) > MAX_DOMAIN_LENGTH]

        if too_long:
            raise HTTPException(422, f"domains longer than {MAX_DOMAIN_LENGTH} "
                                     f"characters at positions {too_long[:10]}")
        
        wait = limiter.take(client, len(request.domains))
        if wait:
            REQUESTS.labels(client=client, status="429").inc()
            raise HTTPException(429, f"rate limit of {per_minute} domains per minute exceeded",
                                headers={"Retry-After": str(int(wait))})
        
        model = predictor()
        threshold = request.threshold if request.threshold is not None else default_threshold

        start = time.perf_counter()
        results = model.score(request.domains, threshold)
        REQUEST_SECONDS.observe(time.perf_counter() - start)

        BATCH_SIZE.observe(len(results))
        summary = {"checked": len(results), "phishing": 0, "legitimate": 0, "errors": 0}

        for r in results:
            if "error" in r:
                summary["errors"] += 1
                CHECKS.labels(result="error").inc()
                continue
            
            verdict = "phishing" if r["is_phishing"] else "legitimate"
            summary[verdict] += 1
            CHECKS.labels(result=verdict).inc()
            SCORES.observe(r["score"])
        REQUESTS.labels(client=client, status="200").inc()

        if state["pool"] is not None:
            background.add_task(store, results, client, model.version, threshold,
                                request.source)

        return {"model_version": model.version, "threshold": threshold, "summary": summary, "results": results}

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
