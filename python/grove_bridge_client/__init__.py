"""A thin Python client for Grove Bridge, speaking Bridge Protocol v1 over wss://<machine>/ws.

BridgeClient is one connection; BridgeLink keeps one connected, with backoff and a status.
"""
from .client import PROTOCOL, BridgeClient, frame_bytes, valid_key
from .errors import BridgeClientError, BridgeError, ConnectionLost, Refused, TooOld, Unanswered
from .link import BridgeLink
from .url import bridge_url
from .usage import cache_hit_rate, merge_usage

__version__ = "1.3.0a0"

__all__ = [
    "PROTOCOL",
    "BridgeClient",
    "BridgeLink",
    "BridgeClientError",
    "BridgeError",
    "ConnectionLost",
    "Refused",
    "TooOld",
    "Unanswered",
    "bridge_url",
    "cache_hit_rate",
    "merge_usage",
    "frame_bytes",
    "valid_key",
    "__version__",
]
