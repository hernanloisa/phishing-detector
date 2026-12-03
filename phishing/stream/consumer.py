"""Consumer of the Certificate Transparency stream: certstream -> API.

    certstream-server-go --WebSocket--> reader --queue--> workers --HTTP--> /v1/check

The reader cleans every message, skips known domains and recent repeats (stream/pipeline.py) and never waits; the workers send batches to the API
with source "stream" (the API stores only the flagged ones). The consumer is just another client of the shared service, with its own API key: its load is
what makes the API scale.
Failures:
  - WebSocket closed: reconnect with backoff (1, 2, 4 ... 30 s).
  - API 429: wait what Retry-After says. 5xx or no connection: backoff. After MAX_RETRIES the batch is dropped and counted (api_unavailable).
  - API 4xx (bad key, bad request): drop and count (rejected); retrying would fail the same way.
  - Queue full (the API is slower than the stream): drop and count (queue_full).
Memory is bounded on purpose (queue and dedup set), so under a long outage domains are lost; how many is visible in stream_domains_dropped_total.

Configuration (environment variables):
  API_KEY          required: the key of the "certstream" client
  CERTSTREAM_URL   ws://127.0.0.1:8090/domains-only
  API_URL          http://127.0.0.1:8080
  BATCH_SIZE 500 · BATCH_WAIT 1.0 s · WORKERS 4 · QUEUE_SIZE 50000
  DEDUP_SIZE 500000 · MAX_RETRIES 5 · METRICS_PORT 9101
  KNOWN_DOMAINS_FILE  data/processed/known_domains.txt (analysis/known_domains.py);
                      without it nothing is skipped as known

Usage (from the phishing/ folder):
    API_KEY=... python -m stream.consumer
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx
import websockets
from prometheus_client import Counter, Gauge, Histogram, start_http_server

from stream.pipeline import RecentSet, accept, load_known, take_batch

# Written by analysis/known_domains.py; the same path as its default output.
DEFAULT_KNOWN = Path(__file__).resolve().parents[2] / "data" / "processed" / "known_domains.txt"

RECEIVED = Counter("stream_domains_received_total", "Domains received from CT")
SKIPPED = Counter("stream_domains_skipped_total",
                  "Domains not sent: invalid, known registrable domain or recent repeat",
                  ["reason"])
DROPPED = Counter("stream_domains_dropped_total", "Domains lost, by reason", ["reason"])
CHECKED = Counter("stream_domains_checked_total", "Domains checked by the API", ["result"])
QUEUE_LENGTH = Gauge("stream_queue_length", "Domains waiting to be sent")
API_REQUESTS = Counter("stream_api_requests_total", "Calls to the API", ["status"])
API_SECONDS = Histogram("stream_api_request_seconds", "Latency of one batch call")
RECONNECTS = Counter("stream_websocket_reconnects_total", "WebSocket reconnections")
LAST_MESSAGE = Gauge("stream_last_message_timestamp_seconds",
                     "When the last CT message arrived (stale = no stream)")


@dataclass
class Config:
    api_key: str
    certstream_url: str = "ws://127.0.0.1:8090/domains-only"
    api_url: str = "http://127.0.0.1:8080"
    batch_size: int = 500
    batch_wait: float = 1.0
    workers: int = 4
    queue_size: int = 50_000
    dedup_size: int = 500_000
    max_retries: int = 5
    metrics_port: int = 9101
    known_domains_file: Path = DEFAULT_KNOWN

    @classmethod
    def from_env(cls) -> "Config":
        key = os.environ.get("API_KEY")
        if not key:
            raise SystemExit("set API_KEY (the key of the certstream client)")
        env = os.environ.get
        return cls(
            api_key=key,
            certstream_url=env("CERTSTREAM_URL", cls.certstream_url),
            api_url=env("API_URL", cls.api_url),
            batch_size=int(env("BATCH_SIZE", cls.batch_size)),
            batch_wait=float(env("BATCH_WAIT", cls.batch_wait)),
            workers=int(env("WORKERS", cls.workers)),
            queue_size=int(env("QUEUE_SIZE", cls.queue_size)),
            dedup_size=int(env("DEDUP_SIZE", cls.dedup_size)),
            max_retries=int(env("MAX_RETRIES", cls.max_retries)),
            metrics_port=int(env("METRICS_PORT", cls.metrics_port)),
            known_domains_file=Path(env("KNOWN_DOMAINS_FILE", cls.known_domains_file)),
        )


def backoff(attempt: int) -> float:
    return min(2 ** attempt, 30)


async def read_stream(url: str, recent: RecentSet, queue: asyncio.Queue,
                      known: frozenset[str] = frozenset()) -> None:
    """Reads the CT WebSocket forever, reconnecting when it closes."""
    attempt = 0
    while True:
        try:
            # ping every 30 s: the server drops clients silent for 60 s
            async with websockets.connect(url, ping_interval=30, max_size=2**22) as ws:
                attempt = 0
                print(f"connected to {url}", flush=True)
                async for raw in ws:
                    message = json.loads(raw)
                    if message.get("message_type") != "dns_entries":
                        continue
                    
                    counts = accept(message.get("data", []), recent, queue, known)
                    RECEIVED.inc(counts["received"])
                    for reason in ("invalid", "known", "duplicate"):
                        SKIPPED.labels(reason=reason).inc(counts[reason])
                    if counts["queue_full"]:
                        DROPPED.labels(reason="queue_full").inc(counts["queue_full"])

                    QUEUE_LENGTH.set(queue.qsize())
                    LAST_MESSAGE.set_to_current_time()
        except (OSError, websockets.ConnectionClosed, json.JSONDecodeError) as exc:
            RECONNECTS.inc()
            wait = backoff(attempt)
            attempt += 1
            print(f"stream lost ({type(exc).__name__}: {exc}); reconnecting in {wait} s",
                  flush=True)
            await asyncio.sleep(wait)


async def send_batch(client: httpx.AsyncClient, batch: list[str], max_retries: int,
                     wait_for: Callable[[int], float] = backoff) -> str:
    """Sends one batch to /v1/check. Returns ok, rejected or api_unavailable."""
    for attempt in range(max_retries + 1):
        try:
            with API_SECONDS.time():
                response = await client.post("/v1/check",
                                             json={"domains": batch, "source": "stream"})
        except httpx.HTTPError as exc:
            API_REQUESTS.labels(status="connection_error").inc()
            wait = wait_for(attempt)
            reason = f"{type(exc).__name__}"
        else:
            API_REQUESTS.labels(status=str(response.status_code)).inc()
            if response.status_code == 200:
                summary = response.json()["summary"]

                for result in ("phishing", "legitimate"):
                    CHECKED.labels(result=result).inc(summary[result])

                CHECKED.labels(result="error").inc(summary["errors"])

                return "ok"
            if response.status_code == 429:
                wait = float(response.headers.get("Retry-After", "1"))
            elif response.status_code >= 500:
                wait = wait_for(attempt)
            else:  # 401, 413, 422...: the same request would fail again
                DROPPED.labels(reason="rejected").inc(len(batch))
                print(f"batch rejected by the API: {response.status_code} {response.text[:200]}",
                      flush=True)
                return "rejected"
            
            reason = f"HTTP {response.status_code}"
        if attempt < max_retries:
            print(f"API not available ({reason}); retry {attempt + 1}/{max_retries} "
                  f"in {wait:g} s", flush=True)
            await asyncio.sleep(wait)
            
    DROPPED.labels(reason="api_unavailable").inc(len(batch))
    return "api_unavailable"


async def worker(queue: asyncio.Queue, client: httpx.AsyncClient, config: Config) -> None:
    while True:
        batch = await take_batch(queue, config.batch_size, config.batch_wait)
        QUEUE_LENGTH.set(queue.qsize())
        await send_batch(client, batch, config.max_retries)


async def run(config: Config) -> None:
    queue: asyncio.Queue = asyncio.Queue(maxsize=config.queue_size)
    recent = RecentSet(config.dedup_size)
    known = load_known(config.known_domains_file)
    print(f"{len(known):,} known registrable domains from {config.known_domains_file}"
          if known else f"no {config.known_domains_file}: no domain is skipped as known",
          flush=True)
    async with httpx.AsyncClient(base_url=config.api_url, timeout=10.0,
                                 headers={"X-API-Key": config.api_key}) as client:
        await asyncio.gather(
            read_stream(config.certstream_url, recent, queue, known),
            *(worker(queue, client, config) for _ in range(config.workers)),
        )


def main() -> None:
    config = Config.from_env()
    start_http_server(config.metrics_port)
    print(f"metrics on :{config.metrics_port}/metrics; sending to {config.api_url}", flush=True)
    try:
        asyncio.run(run(config))
    except KeyboardInterrupt:
        print("stopped", flush=True)


if __name__ == "__main__":
    main()
