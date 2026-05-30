"""
Event ingestion endpoint — POST /events/ingest

Accepts batches of up to 500 events, validates schema, deduplicates by
event_id (idempotent), and stores in SQLite.

# PROMPT: Create the event ingestion endpoint that accepts batches, validates,
#         deduplicates, and returns structured success/error responses.
# CHANGES MADE: Added idempotency via INSERT OR IGNORE, batch size validation,
#               and detailed error reporting per event.
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from fastapi import APIRouter, HTTPException

from api.database import get_database
from api.models import EventBatch, IngestResponse

logger = logging.getLogger("store_intelligence.ingestion")

router = APIRouter(tags=["ingestion"])


@router.post(
    "/events/ingest",
    response_model=IngestResponse,
    summary="Ingest a batch of detection events",
    description="Accepts up to 500 events per batch. Idempotent — duplicate event_ids are skipped.",
)
async def ingest_events(batch: EventBatch) -> IngestResponse:
    """
    Ingest a batch of structured events from the detection pipeline.
    
    - Validates each event against the schema
    - Deduplicates by event_id (safe to call twice with same payload)
    - Returns counts of accepted, duplicated, and errored events
    """
    db = get_database()

    # Convert Pydantic models to dicts for database insertion
    events_data = [event.model_dump() for event in batch.events]

    # Perform batch ingestion with deduplication
    accepted, duplicates, errors, error_details = db.ingest_events_batch(events_data)

    logger.info(
        f"Ingestion complete: {accepted} accepted, {duplicates} duplicates, {errors} errors "
        f"(batch size: {len(batch.events)})"
    )

    return IngestResponse(
        accepted=accepted,
        duplicates=duplicates,
        errors=errors,
        error_details=error_details,
    )
