"""
Anomaly detection endpoint — GET /stores/{store_id}/anomalies

Detects active operational anomalies:
- BILLING_QUEUE_SPIKE: queue depth exceeds rolling average
- CONVERSION_DROP: conversion rate drops vs 7-day average
- DEAD_ZONE: zone with no visits in 30+ minutes

Each anomaly has severity (INFO/WARN/CRITICAL) and a suggested action.

# PROMPT: Build anomaly detection with three anomaly types, severity levels,
#         and actionable suggestions for store operations teams.
# CHANGES MADE: Added threshold-based severity classification and meaningful
#               suggested actions based on anomaly type and magnitude.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter

from api.database import get_database
from api.models import (
    Anomaly,
    AnomaliesResponse,
    AnomalySeverity,
    AnomalyType,
)

logger = logging.getLogger("store_intelligence.anomalies")

router = APIRouter(tags=["anomalies"])


@router.get(
    "/stores/{store_id}/anomalies",
    response_model=AnomaliesResponse,
    summary="Active operational anomalies",
    description=(
        "Detects queue spikes, conversion drops, and dead zones. "
        "Returns severity level and suggested actions for each anomaly."
    ),
)
async def get_anomalies(store_id: str) -> AnomaliesResponse:
    """Detect and return active anomalies for a store."""
    db = get_database()
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()

    anomaly_data = db.get_anomaly_data(store_id)
    anomalies: list[Anomaly] = []

    # ---- Anomaly 1: BILLING_QUEUE_SPIKE ----
    queue_depth = anomaly_data["queue_depth"]
    avg_queue = anomaly_data["avg_queue_depth"]

    if avg_queue > 0 and queue_depth > avg_queue * 1.5:
        # Queue is significantly above average
        ratio = queue_depth / avg_queue
        if ratio > 3.0:
            severity = AnomalySeverity.CRITICAL
        elif ratio > 2.0:
            severity = AnomalySeverity.WARN
        else:
            severity = AnomalySeverity.INFO

        anomalies.append(Anomaly(
            anomaly_type=AnomalyType.BILLING_QUEUE_SPIKE,
            severity=severity,
            description=(
                f"Billing queue depth ({queue_depth}) is {ratio:.1f}x the "
                f"historical average ({avg_queue:.1f})"
            ),
            detected_at=now_iso,
            metric_value=float(queue_depth),
            baseline_value=round(avg_queue, 2),
            suggested_action=(
                "Open additional billing counters immediately"
                if severity == AnomalySeverity.CRITICAL
                else "Monitor queue and prepare to open additional counters"
            ),
        ))
    elif queue_depth >= 5 and avg_queue == 0:
        # No historical baseline but queue is building
        anomalies.append(Anomaly(
            anomaly_type=AnomalyType.BILLING_QUEUE_SPIKE,
            severity=AnomalySeverity.WARN,
            description=f"Billing queue depth is {queue_depth} (no historical baseline available)",
            detected_at=now_iso,
            metric_value=float(queue_depth),
            baseline_value=0.0,
            suggested_action="Monitor queue depth and open additional counters if needed",
        ))

    # ---- Anomaly 2: CONVERSION_DROP ----
    today_conversion = anomaly_data["today_conversion"]
    hist_conversion = anomaly_data["hist_conversion"]

    if hist_conversion > 0 and today_conversion < hist_conversion * 0.7:
        # Today's conversion is more than 30% below historical
        drop_pct = ((hist_conversion - today_conversion) / hist_conversion) * 100

        if drop_pct > 50:
            severity = AnomalySeverity.CRITICAL
        elif drop_pct > 30:
            severity = AnomalySeverity.WARN
        else:
            severity = AnomalySeverity.INFO

        anomalies.append(Anomaly(
            anomaly_type=AnomalyType.CONVERSION_DROP,
            severity=severity,
            description=(
                f"Today's conversion rate ({today_conversion:.1%}) is "
                f"{drop_pct:.1f}% below the historical average ({hist_conversion:.1%})"
            ),
            detected_at=now_iso,
            metric_value=round(today_conversion, 4),
            baseline_value=round(hist_conversion, 4),
            suggested_action=(
                "Investigate store experience: check staff availability, "
                "product stockouts, and billing queue wait times"
                if severity == AnomalySeverity.CRITICAL
                else "Review zone dwell patterns for changes in customer behavior"
            ),
        ))

    # ---- Anomaly 3: DEAD_ZONE ----
    dead_zones = anomaly_data.get("dead_zones", [])
    for zone_id in dead_zones:
        anomalies.append(Anomaly(
            anomaly_type=AnomalyType.DEAD_ZONE,
            severity=AnomalySeverity.INFO,
            description=f"Zone '{zone_id}' has had no visitor activity in the last 30 minutes",
            detected_at=now_iso,
            metric_value=0.0,
            baseline_value=1.0,  # Expected: at least some activity
            suggested_action=(
                f"Check if zone '{zone_id}' displays and signage are properly set up; "
                "consider repositioning high-interest products"
            ),
        ))

    logger.info(
        f"Anomaly check for {store_id}: {len(anomalies)} anomalies detected"
    )

    return AnomaliesResponse(
        store_id=store_id,
        anomalies=anomalies,
        checked_at=now_iso,
    )
