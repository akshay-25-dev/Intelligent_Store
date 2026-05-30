"""
Health check endpoint — GET /health

This is what an on-call engineer checks first.
Reports: service status, uptime, database state, last event per store,
and STALE_FEED warnings if any store hasn't received events in 10+ minutes.

# PROMPT: Create a production health endpoint that reports service status,
#         per-store feed freshness, and STALE_FEED warnings.
# CHANGES MADE: Added database connectivity check, uptime tracking, and
#               configurable stale threshold via environment variable.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone, timedelta

from fastapi import APIRouter

from api.database import get_database
from api.models import HealthResponse, StoreFeedStatus

logger = logging.getLogger("store_intelligence.health")

router = APIRouter(tags=["health"])

# Configurable stale feed threshold (default: 10 minutes)
STALE_THRESHOLD_MINUTES = int(os.environ.get("STALE_THRESHOLD_MINUTES", "10"))


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Service health status",
    description=(
        "Reports service health, database status, per-store feed freshness, "
        "and STALE_FEED warnings. This is what an on-call engineer checks first."
    ),
)
async def health_check() -> HealthResponse:
    """Check service health and report status."""
    db = get_database()
    warnings: list[str] = []
    db_status = "connected"

    try:
        health_data = db.get_health_data()
    except Exception as e:
        logger.error(f"Database health check failed: {e}")
        return HealthResponse(
            status="unhealthy",
            uptime_seconds=db.uptime_seconds,
            database_status=f"error: {str(e)}",
            warnings=["DATABASE_UNREACHABLE"],
        )

    now = datetime.now(timezone.utc)
    store_statuses: list[StoreFeedStatus] = []

    for store_data in health_data["stores"]:
        store_id = store_data["store_id"]
        last_event_at = store_data.get("last_event_at")
        event_count = store_data.get("event_count", 0)

        is_stale = False
        if last_event_at:
            try:
                # Parse the timestamp — handle both formats
                last_dt = datetime.fromisoformat(
                    last_event_at.replace("Z", "+00:00")
                )
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                
                time_since = now - last_dt
                if time_since > timedelta(minutes=STALE_THRESHOLD_MINUTES):
                    is_stale = True
                    warnings.append(
                        f"STALE_FEED: {store_id} — last event {time_since.total_seconds() / 60:.1f} minutes ago"
                    )
            except (ValueError, TypeError):
                is_stale = True
                warnings.append(f"STALE_FEED: {store_id} — unparseable timestamp")

        store_statuses.append(StoreFeedStatus(
            store_id=store_id,
            last_event_at=last_event_at,
            event_count=event_count,
            is_stale=is_stale,
        ))

    # Determine overall status
    if db_status != "connected":
        status = "unhealthy"
    elif any(s.is_stale for s in store_statuses):
        status = "degraded"
    else:
        status = "healthy"

    return HealthResponse(
        status=status,
        uptime_seconds=round(health_data["uptime_seconds"], 2),
        database_status=db_status,
        total_events=health_data["total_events"],
        stores=store_statuses,
        warnings=warnings,
    )
