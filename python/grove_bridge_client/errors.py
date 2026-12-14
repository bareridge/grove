"""What can go wrong talking to a bridge."""


class BridgeClientError(Exception):
    """Every error this package raises."""


class Refused(BridgeClientError):
    """The bridge turned the connection away: 401 (not through tailscale serve) or 403 (a login
    or origin it doesn't allow). Retrying soon won't help; a change on that machine will."""

    def __init__(self, status: int, reason: str):
        super().__init__(f"{status} {reason}")
        self.status = status
        self.reason = reason


class TooOld(BridgeClientError):
    """The bridge speaks no Bridge Protocol v1 (its first message wasn't `bridge`)."""


class ConnectionLost(BridgeClientError):
    """The connection ended while something waited for an answer."""


class Unanswered(BridgeClientError):
    """No answer came in time."""


class BridgeError(BridgeClientError):
    """The bridge answered `error`: its message, to show as is."""
