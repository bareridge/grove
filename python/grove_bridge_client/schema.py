"""Validating messages against Bridge Protocol v1's JSON Schema (protocol/v1/ in grove-bridge).

Needs the `jsonschema` package (`pip install grove-bridge-client[schema]`); the client itself
doesn't. The schema ships inside this package, a copy of protocol/v1/bridge-protocol.schema.json
that grove-bridge's tests keep equal to it.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List

SCHEMA_FILE = Path(__file__).with_name("bridge-protocol.schema.json")


def load() -> Dict[str, Any]:
    """The schema, as JSON."""
    return json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def _validator(root: str):
    from jsonschema import Draft202012Validator

    schema = load()
    return Draft202012Validator({"$schema": schema["$schema"], "$ref": f"#/$defs/{root}", "$defs": schema["$defs"]})


def errors(root: str, msg: Any) -> List[str]:
    """Why msg isn't valid as `root` ("ToBridge", "FromBridge", "BridgeInfo", or a message's own
    definition such as "to.watch"); [] when it is."""
    return [f"{'/'.join(map(str, e.absolute_path)) or '(top)'}: {e.message}" for e in _validator(root).iter_errors(msg)]


def _check(root: str, msg: Any) -> None:
    found = errors(root, msg)
    if found:
        raise ValueError(f"not a valid {root} message: " + "; ".join(found[:5]))


def validate_to_bridge(msg: Any) -> None:
    """Raises ValueError unless msg is a v1 message a client may send."""
    _check("ToBridge", msg)


def validate_from_bridge(msg: Any) -> None:
    """Raises ValueError unless msg is a v1 message from a bridge. A client must still ignore,
    not reject, a message whose type it doesn't know: this is for tests and fixtures."""
    _check("FromBridge", msg)


def validate_info(info: Any) -> None:
    """Raises ValueError unless info is a valid GET /info body (the `bridge` message's `bridge`)."""
    _check("BridgeInfo", info)
