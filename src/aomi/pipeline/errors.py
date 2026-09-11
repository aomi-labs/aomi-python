"""Error type raised by the Pipeline client.

The public API answers every failure with ``{"error": {"code", "message", "requestId"?, "details"?}}``.
When the api-server forwards a backend rejection, the backend's own envelope rides inside
``details.error``; ``backend_code`` lifts that inner code so callers can branch on it.
``retryable`` is derived client-side (the wire carries no such flag).
"""

from __future__ import annotations

from typing import Any, Mapping


class PipelineError(Exception):
    """A failed Pipeline call: HTTP status, stable error code, and the request id to quote in support."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        request_id: str | None = None,
        details: Any = None,
        backend_code: str | None = None,
        method: str = "",
        path: str = "",
    ) -> None:
        self.status = status
        self.code = code
        self.message = message
        self.request_id = request_id
        self.details = details
        self.backend_code = backend_code
        self.method = method
        self.path = path
        where = f" ({method} {path})" if method or path else ""
        rid = f" [request {request_id}]" if request_id else ""
        super().__init__(f"{status} {code}: {message}{where}{rid}")

    @property
    def retryable(self) -> bool:
        """Transient admission contention is distinct from a changed/stale Build."""
        return (
            self.status in (0, 408, 429)
            or self.status >= 500
            or self.status == 409 and self.code in {"session_busy", "operation_in_flight"}
        )

    @property
    def is_stale_build(self) -> bool:
        """The build no longer matches what the backend would rebuild (409)."""
        return self.status == 409 and self.code not in {"session_busy", "operation_in_flight"}

    @property
    def is_build_rejected(self) -> bool:
        """The build was rejected at validation or simulation time (422)."""
        return self.status == 422

    @classmethod
    def from_response(
        cls,
        status: int,
        body: Any,
        headers: Mapping[str, str] | None = None,
        *,
        method: str = "",
        path: str = "",
    ) -> "PipelineError":
        headers = headers or {}
        err: Any = body.get("error") if isinstance(body, dict) else None
        if isinstance(err, dict):
            code = str(err.get("code") or "unknown")
            message = str(err.get("message") or "")
            request_id = err.get("requestId") or err.get("request_id")
            details = err.get("details")
        elif isinstance(err, str):
            code, message, request_id, details = err, err, None, None
        else:
            code = "http_error"
            message = body if isinstance(body, str) else ""
            request_id, details = None, None
        if not request_id:
            request_id = headers.get("x-request-id") or headers.get("X-Request-Id")
        backend_code = None
        if isinstance(details, dict):
            inner = details.get("error")
            if isinstance(inner, dict) and inner.get("code"):
                backend_code = str(inner["code"])
                if not message and inner.get("message"):
                    message = str(inner["message"])
            elif isinstance(inner, str) and inner:
                backend_code = inner
        return cls(
            status,
            code,
            message,
            request_id=request_id,
            details=details,
            backend_code=backend_code,
            method=method,
            path=path,
        )

    @classmethod
    def transport(cls, exc: BaseException, *, method: str = "", path: str = "") -> "PipelineError":
        return cls(0, "transport", f"{type(exc).__name__}: {exc}", method=method, path=path)
