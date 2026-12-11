"""The consumer's logic without any network: clean, deduplicate, queue, batch.

Measured on the real stream (stage 5): ~5,200 domains/s arrive, but each hostname comes ~3 times within two minutes (the same certificate is logged in
2-3 CT logs, as a precertificate and as the final one, plus "*." wildcards).
Removing those repetitions before calling the API cuts the work by three.

Running the model over it then flagged 58% of the stream: most certificates are machines of big, established domains (aws.dev, azure.com, sfdc.net ...).
The first layer looks for NEW domains, so `accept` also skips hostnames of a known registrable domain (Umbrella top-1M, analysis/known_domains.py) and
checks each registrable domain once: dyingbirds.com alone sent 5,070 hash-like subdomains in a minute.
"""

from __future__ import annotations

import asyncio
from functools import lru_cache
import time
from pathlib import Path

from core.urls import normalize
from service.predictor import check_hostname


def clean(name: str) -> str | None:
    """Lowercase, without "*." / "www." / a trailing dot. None if nothing is left.

    Only a light cleanup to deduplicate; the API does the real normalization and validation (and returns an error for what is not a hostname).
    """
    name = name.strip().lower()
    if name.startswith("*."):
        name = name[2:]
    name = name.rstrip(".")
    if name.startswith("www."):
        name = name[4:]
    return name if name and "*" not in name else None


class RecentSet:
    """Remembers the last `max_size` keys (least recently seen goes first).

    Bounded on purpose: at ~900 new registrable domains per second an unbounded set would eat all the memory in hours. With 500,000 entries (~100 MB) it
    covers the last few minutes, which is where the repetitions concentrate.
    """

    def __init__(self, max_size: int):
        self.max_size = max_size
        self._items: dict[str, None] = {}  # dicts keep insertion order

    def seen(self, key: str) -> bool:
        """True if `key` was seen recently; it is remembered either way."""
        if key in self._items:
            del self._items[key]  # move to the end: recently seen again
            self._items[key] = None
            return True
        self._items[key] = None
        if len(self._items) > self.max_size:
            del self._items[next(iter(self._items))]
        return False

    def __len__(self) -> int:
        return len(self._items)


def load_known(path: Path | None) -> frozenset[str]:
    """Known registrable domains, one per line. Empty if there is no file."""
    if path is None or not path.exists():
        return frozenset()
    return frozenset(line.strip() for line in path.read_text().splitlines() if line.strip())


LOOKUP_CACHE_SIZE = 200_000


@lru_cache(maxsize=LOOKUP_CACHE_SIZE)
def lookup(name: str) -> tuple[str, str] | None:
    """(hostname, registrable domain) of a cleaned name, or None if it is not a public hostname.

    Cached and bounded (~50 MB): the CT stream repeats names a lot (the same certificate in several logs, renewals),
    and normalizing every name was most of the consumer's CPU (stage 11 profile).
    """
    try:
        normalized = normalize(name)
        check_hostname(normalized)  # the same validation the API applies
    except ValueError:
        return None
    return normalized.hostname, normalized.registrable_domain


def accept(names: list[str], recent: RecentSet, queue: asyncio.Queue,
           known: frozenset[str] = frozenset()) -> dict:
    """Cleans one stream message and queues the hostnames worth checking.

    Skipped: names that are not hostnames (invalid), hostnames of a known registrable domain (known) and registrable domains already checked
    recently (duplicate). Never blocks: if the queue is full the hostname is dropped and counted. Waiting would make the WebSocket fall behind and the
    CT server would disconnect us, losing even more.
    """
    counts = {"received": 0, "invalid": 0, "known": 0, "duplicate": 0,
              "queued": 0, "queue_full": 0}
    for raw in names:
        counts["received"] += 1
        name = clean(raw)
        found = lookup(name) if name else None
        if found is None:
            counts["invalid"] += 1
            continue
        hostname, registrable = found
        if registrable in known:
            counts["known"] += 1
            continue
        if recent.seen(registrable):
            counts["duplicate"] += 1
            continue
        try:
            queue.put_nowait(hostname)
            counts["queued"] += 1
        except asyncio.QueueFull:
            counts["queue_full"] += 1
    return counts


async def take_batch(queue: asyncio.Queue, size: int, wait: float) -> list[str]:
    """Waits for the first item, then collects up to `size` or until `wait` seconds.

    Big batches are cheaper for the API; the wait caps how old a domain can get before it is checked when the stream is slow.
    """
    batch = [await queue.get()]
    deadline = time.monotonic() + wait
    while len(batch) < size:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            batch.append(await asyncio.wait_for(queue.get(), remaining))
        except TimeoutError:
            break
    return batch
