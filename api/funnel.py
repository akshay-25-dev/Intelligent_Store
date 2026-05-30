"""
Conversion funnel endpoint — GET /stores/{store_id}/funnel

Computes the conversion funnel: Entry → Zone Visit → Billing Queue → Purchase
with counts and drop-off percentages at each stage.

Session-based — re-entries do not cause double-counting.

# PROMPT: Build the funnel endpoint showing visitor journey from entry to purchase
#         with drop-off percentages, ensuring no double-counting of re-entries.
# CHANGES MADE: Used visitor_id-based deduplication at each stage and proper
#               POS correlation for the purchase stage.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Query

from api.database import get_database
from api.models import FunnelResponse, FunnelStage

logger = logging.getLogger("store_intelligence.funnel")

router = APIRouter(tags=["analytics"])


@router.get(
    "/stores/{store_id}/funnel",
    response_model=FunnelResponse,
    summary="Conversion funnel with drop-off analysis",
    description=(
        "Shows the visitor journey through four stages: Entry → Zone Visit → "
        "Billing Queue → Purchase. Includes drop-off % at each transition."
    ),
)
async def get_funnel(
    store_id: str,
    date: str = Query(
        None,
        description="Date filter (YYYY-MM-DD). Defaults to today.",
        pattern=r"^\d{4}-\d{2}-\d{2}$",
    ),
) -> FunnelResponse:
    """Compute and return the conversion funnel for a store."""
    db = get_database()

    if not date:
        date = db.get_latest_event_date(store_id) or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    funnel_data = db.get_funnel_data(store_id, date)

    # Build funnel stages with drop-off calculations
    stages_raw = [
        ("Entry", funnel_data["entry"]),
        ("Zone Visit", funnel_data["zone_visit"]),
        ("Billing Queue", funnel_data["billing_queue"]),
        ("Purchase", funnel_data["purchase"]),
    ]

    stages = []
    for i, (name, count) in enumerate(stages_raw):
        if i == 0:
            drop_off = 0.0
        else:
            prev_count = stages_raw[i - 1][1]
            if prev_count > 0:
                drop_off = round(((prev_count - count) / prev_count) * 100, 2)
            else:
                drop_off = 0.0

        stages.append(FunnelStage(
            stage=name,
            count=count,
            drop_off_percent=max(drop_off, 0.0),  # Clamp to 0 minimum
        ))

    # Overall conversion rate
    entry_count = funnel_data["entry"]
    purchase_count = funnel_data["purchase"]
    overall_conversion = round(purchase_count / entry_count, 4) if entry_count > 0 else 0.0

    logger.info(
        f"Funnel for {store_id} on {date}: "
        f"entry={entry_count} → purchase={purchase_count} "
        f"(conversion={overall_conversion:.2%})"
    )

    return FunnelResponse(
        store_id=store_id,
        date=date,
        stages=stages,
        overall_conversion_rate=overall_conversion,
    )
