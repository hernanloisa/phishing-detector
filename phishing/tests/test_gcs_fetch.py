"""Tests for the Cloud Storage download of the init containers (no network)."""

import io
import json

from service.gcs_fetch import fetch, object_url


class FakeOpener:
    """Answers the metadata server and the Storage API from a dict."""

    def __init__(self, objects):
        self.objects = objects
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if "metadata.google.internal" in request.full_url:
            assert request.get_header("Metadata-flavor") == "Google"
            return io.BytesIO(json.dumps({"access_token": "t0k3n"}).encode())
        
        assert request.get_header("Authorization") == "Bearer t0k3n"
        return io.BytesIO(self.objects[request.full_url])


def test_object_url_escapes_the_name():
    assert object_url("b", "registry/v1/model.joblib") == (
        "https://storage.googleapis.com/storage/v1/b/b/o/registry%2Fv1%2Fmodel.joblib?alt=media")


def test_fetch_writes_under_dest_without_the_prefix(tmp_path):
    names = ["registry/v1/model.joblib", "registry/v1/metadata.json"]
    opener = FakeOpener({object_url("bkt", n): f"content of {n}".encode() for n in names})
    written = fetch("bkt", names, tmp_path, strip="registry/", opener=opener)
    assert written == [tmp_path / "v1" / "model.joblib", tmp_path / "v1" / "metadata.json"]
    assert (tmp_path / "v1" / "model.joblib").read_text() == "content of registry/v1/model.joblib"
    assert not list(tmp_path.rglob("*.part"))  # no half-written files left
    assert len(opener.requests) == 3           # one token + two objects
