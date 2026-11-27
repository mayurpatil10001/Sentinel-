"""
Service-layer errors. Services raise these; the HTTP layer maps them to status
codes (app/main.py) and the desktop app shows them in an error dialog.
"""


class ServiceError(Exception):
    """Base class. `detail` is shown to the caller as-is (str or JSON-safe dict)."""
    status_code = 500

    def __init__(self, detail):
        super().__init__(detail if isinstance(detail, str) else str(detail))
        self.detail = detail


class NotFound(ServiceError):
    status_code = 404


class InvalidInput(ServiceError):
    status_code = 422


class Unauthorized(ServiceError):
    status_code = 401


class Unavailable(ServiceError):
    status_code = 503


class UpstreamError(ServiceError):
    status_code = 502
