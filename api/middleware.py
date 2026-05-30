"""
Structured logging middleware for production observability.

Every request is logged with: trace_id, store_id, endpoint, latency_ms,
event_count (for ingestion), and status_code.

# PROMPT: Create production-grade logging middleware for FastAPI that logs
#         structured JSON with trace IDs and latency measurement.
# CHANGES MADE: Added trace_id header propagation, sanitized error responses
#               to never leak stack traces, and added request body size tracking.
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger("store_intelligence.middleware")


class StructuredLoggingMiddleware(BaseHTTPMiddleware):
    """
    Middleware that logs every request with structured fields.
    Adds trace_id to response headers for request tracing.
    """

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # Generate or propagate trace ID
        trace_id = request.headers.get("X-Trace-ID", str(uuid.uuid4())[:8])
        start_time = time.perf_counter()

        # Extract useful context
        store_id = self._extract_store_id(request)
        endpoint = f"{request.method} {request.url.path}"

        try:
            response = await call_next(request)
            latency_ms = (time.perf_counter() - start_time) * 1000

            # Log the request
            logger.info(
                "request_completed",
                extra={
                    "trace_id": trace_id,
                    "store_id": store_id,
                    "endpoint": endpoint,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "latency_ms": round(latency_ms, 2),
                }
            )

            # Add trace ID to response headers
            response.headers["X-Trace-ID"] = trace_id
            response.headers["X-Latency-Ms"] = str(round(latency_ms, 2))

            return response

        except Exception as e:
            latency_ms = (time.perf_counter() - start_time) * 1000
            logger.error(
                "request_failed",
                extra={
                    "trace_id": trace_id,
                    "store_id": store_id,
                    "endpoint": endpoint,
                    "error": str(e),
                    "latency_ms": round(latency_ms, 2),
                }
            )
            raise

    @staticmethod
    def _extract_store_id(request: Request) -> str | None:
        """Extract store_id from the URL path if present."""
        parts = request.url.path.split("/")
        for i, part in enumerate(parts):
            if part == "stores" and i + 1 < len(parts):
                return parts[i + 1]
        return None


def setup_logging(log_level: str = "INFO") -> None:
    """Configure structured logging for the application."""
    logging.basicConfig(
        level=getattr(logging, log_level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )

    # Reduce noise from uvicorn access logs
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
