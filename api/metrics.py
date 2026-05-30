"""
Store metrics endpoint — GET /stores/{store_id}/metrics

Computes real-time store metrics: unique visitors, conversion rate,
average dwell per zone, queue depth, and abandonment rate.

Excludes is_staff=true events from all customer metrics.
Handles zero-traffic gracefully (returns zeroes, not null/errors).

# PROMPT: Build the metrics endpoint that computes real-time store analytics
#         from ingested events with staff exclusion and zero-traffic handling.
# CHANGES MADE: Added POS-based conversion rate calculation using 5-minute
#               billing zone correlation, and proper zero-division handling.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Query

from api.database import get_database
from api.models import MetricsResponse, ZoneDwellMetric

logger = logging.getLogger("store_intelligence.metrics")

router = APIRouter(tags=["analytics"])


@router.get(
    "/stores/{store_id}/metrics",
    response_model=MetricsResponse,
    summary="Real-time store metrics for today",
    description=(
        "Returns unique visitors, conversion rate, average dwell per zone, "
        "current queue depth, and abandonment rate. Excludes staff. Real-time."
    ),
)
async def get_metrics(
    store_id: str,
    date: str = Query(
        None,
        description="Date filter (YYYY-MM-DD). Defaults to today.",
        pattern=r"^\d{4}-\d{2}-\d{2}$",
    ),
) -> MetricsResponse:
    """Compute and return real-time metrics for a store."""
    db = get_database()

    # Default to latest event date for this store (not today)
    if not date:
        date = db.get_latest_event_date(store_id) or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # Unique non-staff visitors
    unique_visitors = db.get_unique_visitors(store_id, date)
    total_entries = db.get_total_entries(store_id, date)

    # Conversion rate: visitors who purchased / total visitors
    converted, total = db.get_conversion_data(store_id, date)
    conversion_rate = round(converted / total, 4) if total > 0 else 0.0

    # Average dwell per zone
    dwell_data = db.get_avg_dwell_per_zone(store_id, date)
    zone_dwells = [
        ZoneDwellMetric(
            zone_id=z["zone_id"],
            avg_dwell_ms=round(z["avg_dwell_ms"], 1),
            visit_count=z["visit_count"],
        )
        for z in dwell_data
    ]

    # Current queue depth
    queue_depth = db.get_queue_depth(store_id)

    # Abandonment rate
    abandoned, total_joins = db.get_abandonment_data(store_id, date)
    abandonment_rate = round(abandoned / total_joins, 4) if total_joins > 0 else 0.0

    # Average basket value
    avg_basket = db.get_avg_basket_value(store_id, date)

    logger.info(
        f"Metrics for {store_id} on {date}: "
        f"visitors={unique_visitors}, conversion={conversion_rate:.2%}"
    )

    return MetricsResponse(
        store_id=store_id,
        date=date,
        unique_visitors=unique_visitors,
        total_entries=total_entries,
        conversion_rate=conversion_rate,
        avg_dwell_per_zone=zone_dwells,
        current_queue_depth=queue_depth,
        abandonment_rate=abandonment_rate,
        avg_basket_value=avg_basket,
    )
