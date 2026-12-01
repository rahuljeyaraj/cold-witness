"""The committed vectors still give what their JSON says.

If this fails after a deliberate change, rerun make_vectors.py and commit
the new vectors with the change.
"""

import json
import pathlib

import pytest

from coldwitness import report
from coldwitness.sim import simulate
from coldwitness.trips import TRIPS
from coldwitness.verify import verify_link, verify_log

VEC = pathlib.Path(__file__).resolve().parent.parent.parent / "vectors"
DOCS = sorted(VEC.glob("*.json"))


def test_vectors_exist():
    assert len(DOCS) >= len(TRIPS) + 3


@pytest.mark.parametrize("path", DOCS, ids=lambda p: p.stem)
def test_vector(path):
    doc = json.loads(path.read_text(encoding="utf-8"))
    if "file" in doc:
        data = (VEC / doc["file"]).read_bytes()
        nonce = bytes.fromhex(doc["nonce"]) if doc["nonce"] else None
        assert report.summary(verify_log(data, nonce)) == doc["expected"]
    if "link" in doc:
        assert verify_link(doc["link"]).valid == doc["link_valid"]


@pytest.mark.parametrize("name", list(TRIPS))
def test_vector_bytes_reproducible(name):
    assert simulate(TRIPS[name][0]).logfile == (VEC / f"{name}.cwlog").read_bytes()
