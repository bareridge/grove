"""The packaged schema is protocol/v1's, and the fixtures check out against it from Python too."""
import json
from pathlib import Path

import pytest

from grove_bridge_client import schema

V1 = Path(__file__).resolve().parents[2] / "protocol" / "v1"


def fixtures(kind):
    return sorted((V1 / "fixtures" / kind).glob("*.json"))


def test_the_packaged_schema_is_protocol_v1s():
    assert schema.SCHEMA_FILE.read_bytes() == (V1 / "bridge-protocol.schema.json").read_bytes(), "copy protocol/v1/bridge-protocol.schema.json into python/grove_bridge_client/"


@pytest.mark.parametrize("path", fixtures("valid/to"), ids=lambda p: p.stem)
def test_valid_to(path):
    schema.validate_to_bridge(json.loads(path.read_text()))


@pytest.mark.parametrize("path", fixtures("valid/from"), ids=lambda p: p.stem)
def test_valid_from(path):
    schema.validate_from_bridge(json.loads(path.read_text()))


@pytest.mark.parametrize("path", fixtures("valid/info"), ids=lambda p: p.stem)
def test_valid_info(path):
    schema.validate_info(json.loads(path.read_text()))


@pytest.mark.parametrize("path", fixtures("invalid/to"), ids=lambda p: p.stem)
def test_invalid_to(path):
    with pytest.raises(ValueError):
        schema.validate_to_bridge(json.loads(path.read_text()))


@pytest.mark.parametrize("path", fixtures("invalid/from"), ids=lambda p: p.stem)
def test_invalid_from(path):
    with pytest.raises(ValueError):
        schema.validate_from_bridge(json.loads(path.read_text()))


def test_errors_say_where():
    assert schema.errors("to.watch", {"t": "watch", "pane": "w1:p1"}) == []
    assert any("pane" in e for e in schema.errors("to.watch", {"t": "watch"}))


def test_the_shared_switch_vector_threads_make_a_valid_switch_message():
    """protocol/v1/vectors/switch-timeline.json: grove's output, and the threads the bridge reads from it."""
    vec = json.loads((V1 / "vectors" / "switch-timeline.json").read_text(encoding="utf-8"))
    schema.validate_from_bridge({"t": "switch", "grove": "local", "threads": vec["threads"]})
    # grove's own output is not the message: its events may lack fields, which the bridge fills in
    assert any("owner" not in t or "phase" not in t for t in vec["grove"]["timeline"] if isinstance(t, dict))
