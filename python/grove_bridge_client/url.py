"""Bridge addresses as people write them, made WebSocket URLs."""
from __future__ import annotations

import re


def bridge_url(text: str) -> str:
    """The WebSocket address `text` means: ws(s)://... as it is (with /ws when it has no path),
    https:// or http:// as wss:// or ws://, a bare host[:port] as wss://<it>/ws. "" when it is
    none of these."""
    text = text.strip()
    m = re.match(r"^(wss?|https?)://([^/\s?#]+)(/[^\s]*)?$", text)
    if m:
        scheme = {"https": "wss", "http": "ws"}.get(m.group(1), m.group(1))
        path = m.group(3) or ""
        return f"{scheme}://{m.group(2)}{path if path not in ('', '/') else '/ws'}"
    if re.match(r"^[A-Za-z0-9.-]+(:\d{1,5})?$", text):
        return f"wss://{text}/ws"
    return ""
