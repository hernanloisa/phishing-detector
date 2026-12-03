"""DNS enrichment of the stream's flagged domains, at a bounded rate.

For each domain the stream flagged, two cheap DNS questions:
  resolves  does the hostname have an A or AAAA record? A phishing domain that does not resolve yet is registered but not in use.
  has_mx    does its registrable domain receive mail (MX record)? Domains set up to send phishing mail often have it from day one.
The answers go to the same row of `predictions`, for the analyst and as candidate features for retraining (stage 10).

Only flagged domains, and at most RATE lookups per second: the stream flags hundreds per second and DNS servers rate-limit. Newest first, so under load
the recent ones are enriched and old ones may stay without it (NULL).
Domain age (RDAP/WHOIS) is left out on purpose: registries allow only a few queries per minute, far from the stream's volume.

Configuration: DATABASE_URL (required), RATE (20/s), BATCH (200), IDLE (5 s), METRICS_PORT (9102).

Usage (from the phishing/ folder):
    DATABASE_URL=postgresql://... python -m stream.enrich
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable

import dns.asyncresolver
import dns.exception
import dns.resolver
import psycopg
from prometheus_client import Counter, start_http_server

from db.migrate import database_url

LOOKUPS = Counter("enrich_lookups_total", "DNS lookups", ["record", "result"])
ENRICHED = Counter("enrich_domains_total", "Flagged domains enriched")

PENDING = (
    "SELECT id, hostname, registrable_domain FROM predictions "
    "WHERE source = 'stream' AND is_phishing AND enriched_at IS NULL "
    "ORDER BY checked_at DESC LIMIT %s"
)

Lookup = Callable[[str, str], Awaitable[bool | None]]


async def dns_lookup(name: str, record: str) -> bool | None:
    """True if `name` has a `record` record, False if it does not, None if DNS failed."""
    try:
        await dns.asyncresolver.resolve(name, record, lifetime=3)
        LOOKUPS.labels(record=record, result="yes").inc()
        return True
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        LOOKUPS.labels(record=record, result="no").inc()
        return False
    except dns.exception.DNSException:
        LOOKUPS.labels(record=record, result="failed").inc()
        return None


async def enrich_one(hostname: str, registrable: str, lookup: Lookup) -> tuple[bool | None, bool | None]:
    a, aaaa, mx = await asyncio.gather(lookup(hostname, "A"), lookup(hostname, "AAAA"),
                                       lookup(registrable, "MX"))
    resolves = True if (a or aaaa) else (None if a is None and aaaa is None else False)
    return resolves, mx


async def enrich_batch(conn: psycopg.Connection, batch: int, rate: float,
                       lookup: Lookup = dns_lookup) -> int:
    """Enriches up to `batch` pending rows at `rate` domains per second. Returns how many."""
    rows = conn.execute(PENDING, (batch,)).fetchall()
    conn.commit()
    for row_id, hostname, registrable in rows:
        started = asyncio.get_running_loop().time()
        resolves, has_mx = await enrich_one(hostname, registrable, lookup)
        with conn.transaction():
            conn.execute("UPDATE predictions SET resolves = %s, has_mx = %s, enriched_at = now() "
                         "WHERE id = %s", (resolves, has_mx, row_id))
        ENRICHED.inc()
        # pace: one domain every 1/rate seconds at most
        elapsed = asyncio.get_running_loop().time() - started
        await asyncio.sleep(max(0.0, 1 / rate - elapsed))
    return len(rows)


async def run(url: str, rate: float, batch: int, idle: float) -> None:
    with psycopg.connect(url) as conn:
        while True:
            if await enrich_batch(conn, batch, rate) == 0:
                await asyncio.sleep(idle)


def main() -> None:
    env = os.environ.get
    port = int(env("METRICS_PORT", "9102"))
    start_http_server(port)
    print(f"metrics on :{port}/metrics", flush=True)
    try:
        asyncio.run(run(database_url(), float(env("RATE", "20")), int(env("BATCH", "200")),
                        float(env("IDLE", "5"))))
    except KeyboardInterrupt:
        print("stopped", flush=True)


if __name__ == "__main__":
    main()
