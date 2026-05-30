"""
Zone heatmap endpoint — GET /stores/{store_id}/heatmap

Returns zone visit frequency and average dwell time, normalized to 0-100 scale,
ready for grid heatmap rendering. Includes confidence flag for low-traffic zones.

# PROMPT: Create heatmap endpoint with normalized 0-100 scoring and confidence
#         flags for zones with insufficient sample size.
# CHANGES MADE: Added proper normalization based on max visit count across all
#               zones, and low_confidence flag when unique visitors < 20.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Query

from api.database import get_database
from api.models import HeatmapResponse, ZoneHeatmapEntry

logger = logging.getLogger("store_intelligence.heatmap")

router = APIRouter(tags=["analytics"])


@router.get(
    "/stores/{store_id}/heatmap",
    response_model=HeatmapResponse,
    summary="Zone visit heatmap data",
    description=(
        "Zone visit frequency + average dwell time, normalized 0-100, "
        "ready for grid heatmap rendering. Includes confidence flag."
    ),
)
async def get_heatmap(
    store_id: str,
    date: str = Query(
        None,
        description="Date filter (YYYY-MM-DD). Defaults to today.",
        pattern=r"^\d{4}-\d{2}-\d{2}$",
    ),
) -> HeatmapResponse:
    """Compute and return zone heatmap data for a store."""
    db = get_database()

    if not date:
        date = db.get_latest_event_date(store_id) or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    heatmap_data = db.get_heatmap_data(store_id, date)

    zones = [
        ZoneHeatmapEntry(
            zone_id=z["zone_id"],
            zone_name=z["zone_id"],  # Use zone_id as name, could be enriched from layout
            visit_count=z["visit_count"],
            avg_dwell_ms=z.get("avg_dwell_ms", 0),
            normalized_score=z.get("normalized_score", 0),
            low_confidence=z.get("low_confidence", True),
        )
        for z in heatmap_data
    ]

    logger.info(f"Heatmap for {store_id} on {date}: {len(zones)} zones")

    return HeatmapResponse(
        store_id=store_id,
        date=date,
        zones=zones,
    )
