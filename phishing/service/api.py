"""HTTP API of the phishing domain checker (adapted from the template's model/serve.py).

Endpoints:
  POST /v1/check     {"domains": ["login-paypal.xyz", ...], "threshold": 0.5}
                     -> one result per domain, in order: score (probability of phishing), verdict, normalized hostname, or an error
  GET  /v1/versions  active model version and the versions in the registry
  GET  /healthz      200 once the model is loaded, 503 before (readiness probe)
  GET  /metrics      Prometheus exposition format
  GET  /             short help

Configuration (environment variables, nothing hardcoded):
  MODEL_VERSION      required, explicit version such as v20261130_211552
  REGISTRY_DIR       folder with the model versions (default: repo/registry)
  DEFAULT_THRESHOLD  verdict threshold when the request does not send one (0.5)
  MAX_BATCH          most domains per request (1000)
  PORT               8080

The model is loaded once, at startup. If it cannot be loaded the process stays up with /healthz in 503 and the cause in the log, so Kubernetes does not send
it traffic and the reason is visible (same pattern as the template).

Usage (from the phishing/ folder):
    MODEL_VERSION=v20261130_211552 python -m service.api
"""

from __future__ import annotations

import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from pydantic import BaseModel, Field

from service.predictor import Predictor
from training.registry import REGISTRY_DIR, list_versions

MAX_DOMAIN_LENGTH = 2048  # a whole URL may be sent; normalize() keeps the hostname

CHECKS = Counter("phishing_checks_total", "Domains checked, by result", ["result"])
REQUEST_SECONDS = Histogram("phishing_check_request_seconds", "Latency of POST /v1/check, whole batch")
BATCH_SIZE = Histogram("phishing_check_batch_size", "Domains per request", buckets=[1, 5, 10, 50, 100, 500, 1000])
SCORES = Histogram("phishing_score", "Scores served (to watch for drift)", buckets=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0])
MODEL_INFO = Gauge("phishing_model_info", "Model version being served", ["version"])

class CheckRequest(BaseModel):
    domains: list[str] = Field(min_length=1, description="domains or URLs to check")
    threshold: float | None = Field(default=None, ge=0.0, le=1.0, description="verdict threshold; the server default if absent")


def create_app(version: str | None = None, registry: Path | None = None,
               default_threshold: float | None = None, max_batch: int | None = None) -> FastAPI:
    """Builds the app. Arguments override the environment (used by the tests)."""
    version = version or os.environ.get("MODEL_VERSION")
    registry = Path(registry or os.environ.get("REGISTRY_DIR", REGISTRY_DIR))
    default_threshold = (default_threshold if default_threshold is not None
                         else float(os.environ.get("DEFAULT_THRESHOLD", "0.5")))
    max_batch = max_batch or int(os.environ.get("MAX_BATCH", "1000"))
    state: dict = {"predictor": None}

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            state["predictor"] = Predictor.load(version, registry)
            MODEL_INFO.labels(version=version).set(1)
            print(f"model {version} loaded from {registry}", flush=True)
        except Exception as exc:  # keep /healthz in 503 so the cause is visible
            print(f"model not loaded: {exc}", flush=True)
        yield

    app = FastAPI(title="phishing-domain-checker", version="1.0.0", lifespan=lifespan)

    def predictor() -> Predictor:
        if state["predictor"] is None:
            raise HTTPException(503, "model not loaded yet, check /healthz and the logs")
        
        return state["predictor"]

    @app.get("/")
    def index() -> dict:
        return {
            "service": "phishing-domain-checker",
            "endpoints": ["POST /v1/check", "GET /v1/versions", "GET /healthz", "GET /metrics", "GET /docs"],
            "example": {"domains": ["galicia-seguridad-login.xyz", "mail.google.com"]},
        }

    @app.get("/healthz")
    def healthz() -> Response:
        if state["predictor"] is None:
            return Response('{"status":"loading"}', status_code=503, media_type="application/json")
        
        return Response(f'{{"status":"ok","model_version":"{version}"}}', media_type="application/json")

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/v1/versions")
    def versions() -> dict:
        return {"active": predictor().info(), "available": list_versions(registry)}

    @app.post("/v1/check")
    def check(request: CheckRequest) -> dict:
        if len(request.domains) > max_batch:
            raise HTTPException(413, f"at most {max_batch} domains per request")
        
        too_long = [i for i, d in enumerate(request.domains) if len(d) > MAX_DOMAIN_LENGTH]
        if too_long:
            raise HTTPException(422, f"domains longer than {MAX_DOMAIN_LENGTH} "
                                     f"characters at positions {too_long[:10]}")
        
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
        return {"model_version": model.version, "threshold": threshold,"summary": summary, "results": results}

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
