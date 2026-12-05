"""Downloads objects from Cloud Storage with the pod's identity: no SDK, no keys.

In GKE with Workload Identity, the metadata server gives the pod a short-lived token of its Google service account (phishing-runtime, which can only READ the
registry bucket). The init containers of the chart use this module to put the model version and the known-domains list where the processes expect them:

    python -m service.gcs_fetch --bucket B --dest /registry --strip registry/ \
        registry/v20261130_211552/model.joblib registry/v20261130_211552/metadata.json

Each object keeps its path under --dest, minus the --strip prefix. A file is written under a temporary name and renamed at the end, so a failed download
never leaves a half-written model behind.
"""

from __future__ import annotations

import argparse
import json
import urllib.request
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

TOKEN_URL = ("http://metadata.google.internal/computeMetadata/v1/"
             "instance/service-accounts/default/token")
CHUNK = 1 << 20

Opener = Callable[[urllib.request.Request], object]


def access_token(opener: Opener = urllib.request.urlopen) -> str:
    request = urllib.request.Request(TOKEN_URL, headers={"Metadata-Flavor": "Google"})
    with opener(request) as response:
        return json.load(response)["access_token"]


def object_url(bucket: str, name: str) -> str:
    return f"https://storage.googleapis.com/storage/v1/b/{bucket}/o/{quote(name, safe='')}?alt=media"


def fetch(bucket: str, names: list[str], dest: Path, strip: str = "", opener: Opener = urllib.request.urlopen) -> list[Path]:
    """Downloads every object; returns the local paths."""
    token = access_token(opener)
    written = []
    for name in names:
        target = dest / name.removeprefix(strip)
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".part")
        request = urllib.request.Request(object_url(bucket, name), headers={"Authorization": f"Bearer {token}"})
        with opener(request) as response, partial.open("wb") as out:
            while chunk := response.read(CHUNK):
                out.write(chunk)
        partial.rename(target)
        print(f"gs://{bucket}/{name} -> {target} ({target.stat().st_size:,} bytes)", flush=True)
        written.append(target)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--dest", type=Path, required=True)
    parser.add_argument("--strip", default="", help="prefix removed from the object names")
    parser.add_argument("objects", nargs="+")
    args = parser.parse_args()
    fetch(args.bucket, args.objects, args.dest, args.strip)


if __name__ == "__main__":
    main()
