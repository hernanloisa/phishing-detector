"""The consumer's logic without any network: clean, deduplicate, queue, batch.

Measured on the real stream (stage 5): ~5,200 domains/s arrive, but each
hostname comes ~3 times within two minutes (the same certificate is logged in
2-3 CT logs, as a precertificate and as the final one, plus "*." wildcards).
Removing those repetitions before calling the API cuts the work by three.
"""

from __future__ import annotations

import asyncio
import time


def clean(name: str) -> str | None:
    """Lowercase, without "*." / "www." / a trailing dot. None if nothing is left.

    Only a light cleanup to deduplicate; the API does the real normalization
    and validation (and returns an error for what is not a hostname).
    """
    name = name.strip().lower()
    if name.startswith("*."):
        name = name[2:]
    name = name.rstrip(".")
    if name.startswith("www."):
        name = name[4:]
    return name if name and "*" not in name else None


class RecentSet:
    """Remembers the last `max_size` hostnames (least recently seen goes first).

    Bounded on purpose: at ~1,700 new hostnames per second an unbounded set
    would eat all the memory in hours. With 500,000 entries (~100 MB) it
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


def accept(names: list[str], recent: RecentSet, queue: asyncio.Queue) -> dict:
    """Cleans one stream message and queues the new hostnames.

    Never blocks: if the queue is full the hostname is dropped and counted.
    Waiting would make the WebSocket fall behind and the CT server would
    disconnect us, losing even more.
    """
    counts = {"received": 0, "duplicate": 0, "queued": 0, "queue_full": 0}
    for raw in names:
        counts["received"] += 1
        name = clean(raw)
        if name is None or recent.seen(name):
            counts["duplicate"] += 1
            continue
        try:
            queue.put_nowait(name)
            counts["queued"] += 1
        except asyncio.QueueFull:
            counts["queue_full"] += 1
    return counts


async def take_batch(queue: asyncio.Queue, size: int, wait: float) -> list[str]:
    """Waits for the first item, then collects up to `size` or until `wait` seconds.

    Big batches are cheaper for the API; the wait caps how old a domain can
    get before it is checked when the stream is slow.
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
