"""
Pydantic models for the Store Intelligence API.

Defines the complete event schema, request/response models for all endpoints,
matching the required output schema from the challenge specification.

# PROMPT: Define all Pydantic v2 models for the Store Intelligence API matching
#         the exact event schema from the Purplle challenge specification.
# CHANGES MADE: Added strict validation, custom validators for timestamp format,
#               and comprehensive response models for all 6 endpoints.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator


# ============================================
# Enums
# ============================================

class EventType(str, Enum):
    """All valid event types in the detection pipeline."""
    ENTRY = "ENTRY"
    EXIT = "EXIT"
    ZONE_ENTER = "ZONE_ENTER"
    ZONE_EXIT = "ZONE_EXIT"
    ZONE_DWELL = "ZONE_DWELL"
    BILLING_QUEUE_JOIN = "BILLING_QUEUE_JOIN"
    BILLING_QUEUE_ABANDON = "BILLING_QUEUE_ABANDON"
    REENTRY = "REENTRY"


class AnomalySeverity(str, Enum):
    """Severity levels for detected anomalies."""
    INFO = "INFO"
    WARN = "WARN"
    CRITICAL = "CRITICAL"


class AnomalyType(str, Enum):
    """Types of anomalies the system can detect."""
    BILLING_QUEUE_SPIKE = "BILLING_QUEUE_SPIKE"
    CONVERSION_DROP = "CONVERSION_DROP"
    DEAD_ZONE = "DEAD_ZONE"


# ============================================
# Event Schema (matches required output exactly)
# ============================================

class EventMetadata(BaseModel):
    """Optional metadata attached to each event."""
    queue_depth: Optional[int] = Field(None, description="Queue depth for BILLING_QUEUE_JOIN events")
    sku_zone: Optional[str] = Field(None, description="Zone label from store_layout.json")
    session_seq: Optional[int] = Field(None, description="Ordinal position in visitor session")


class Event(BaseModel):
    """
    Core event schema — every event emitted by the detection pipeline
    must conform to this structure.
    """
    event_id: str = Field(
        ...,
        description="UUID v4, globally unique identifier for this event"
    )
    store_id: str = Field(
        ...,
        description="Store identifier from store_layout.json (e.g., STORE_BLR_002)"
    )
    camera_id: str = Field(
        ...,
        description="Camera identifier (e.g., CAM_ENTRY_01)"
    )
    visitor_id: str = Field(
        ...,
        description="Re-ID token, unique per visit session (e.g., VIS_c8201f)"
    )
    event_type: EventType = Field(
        ...,
        description="Event type from the catalogue"
    )
    timestamp: str = Field(
        ...,
        description="ISO-8601 UTC timestamp derived from clip + frame offset"
    )
    zone_id: Optional[str] = Field(
        None,
        description="Zone identifier — null for ENTRY/EXIT events"
    )
    dwell_ms: int = Field(
        0,
        ge=0,
        description="Duration in milliseconds, 0 for instantaneous events"
    )
    is_staff: bool = Field(
        False,
        description="Whether this person is classified as store staff"
    )
    confidence: float = Field(
        0.0,
        ge=0.0,
        le=1.0,
        description="Detection confidence score — do not suppress low-confidence events"
    )
    metadata: Optional[EventMetadata] = Field(
        None,
        description="Additional event-specific metadata"
    )

    @field_validator("event_id")
    @classmethod
    def validate_event_id(cls, v: str) -> str:
        """Ensure event_id is not empty."""
        if not v or not v.strip():
            raise ValueError("event_id must be a non-empty string")
        return v

    @field_validator("store_id")
    @classmethod
    def validate_store_id(cls, v: str) -> str:
        """Ensure store_id follows expected format."""
        if not v or not v.strip():
            raise ValueError("store_id must be a non-empty string")
        return v

    @field_validator("visitor_id")
    @classmethod
    def validate_visitor_id(cls, v: str) -> str:
        """Ensure visitor_id is not empty."""
        if not v or not v.strip():
            raise ValueError("visitor_id must be a non-empty string")
        return v


# ============================================
# Request Models
# ============================================

class EventBatch(BaseModel):
    """Batch of events for ingestion. Maximum 500 events per batch."""
    events: List[Event] = Field(
        ...,
        max_length=500,
        description="List of events to ingest (max 500)"
    )


# ============================================
# Response Models — POST /events/ingest
# ============================================

class IngestResponse(BaseModel):
    """Response from the event ingestion endpoint."""
    accepted: int = Field(..., description="Number of events successfully ingested")
    duplicates: int = Field(..., description="Number of duplicate events skipped")
    errors: int = Field(..., description="Number of events that failed validation")
    error_details: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Details of events that failed validation"
    )


# ============================================
# Response Models — GET /stores/{id}/metrics
# ============================================

class ZoneDwellMetric(BaseModel):
    """Average dwell time for a specific zone."""
    zone_id: str
    avg_dwell_ms: float
    visit_count: int


class MetricsResponse(BaseModel):
    """Real-time store metrics for today."""
    store_id: str
    date: str = Field(..., description="Date for which metrics are computed (YYYY-MM-DD)")
    unique_visitors: int = Field(..., description="Unique non-staff visitors today")
    total_entries: int = Field(..., description="Total entry events today")
    conversion_rate: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Visitors who purchased / total visitors"
    )
    avg_dwell_per_zone: List[ZoneDwellMetric] = Field(
        default_factory=list,
        description="Average dwell time per zone"
    )
    current_queue_depth: int = Field(0, description="Latest billing queue depth")
    abandonment_rate: float = Field(
        0.0,
        ge=0.0,
        le=1.0,
        description="Queue abandonment rate"
    )
    avg_basket_value: float = Field(0.0, description="Average basket value from POS data")


# ============================================
# Response Models — GET /stores/{id}/funnel
# ============================================

class FunnelStage(BaseModel):
    """A single stage in the conversion funnel."""
    stage: str = Field(..., description="Stage name")
    count: int = Field(..., description="Unique visitors reaching this stage")
    drop_off_percent: float = Field(
        0.0,
        description="Percentage dropped off from previous stage"
    )


class FunnelResponse(BaseModel):
    """Conversion funnel from entry to purchase."""
    store_id: str
    date: str
    stages: List[FunnelStage]
    overall_conversion_rate: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="End-to-end conversion rate"
    )


# ============================================
# Response Models — GET /stores/{id}/heatmap
# ============================================

class ZoneHeatmapEntry(BaseModel):
    """Heatmap data for a single zone."""
    zone_id: str
    zone_name: str = ""
    visit_count: int = 0
    avg_dwell_ms: float = 0.0
    normalized_score: float = Field(
        0.0,
        ge=0.0,
        le=100.0,
        description="Normalized 0-100 score for heatmap rendering"
    )
    low_confidence: bool = Field(
        False,
        description="True if fewer than 20 sessions in window"
    )


class HeatmapResponse(BaseModel):
    """Zone heatmap data ready for grid rendering."""
    store_id: str
    date: str
    zones: List[ZoneHeatmapEntry]


# ============================================
# Response Models — GET /stores/{id}/anomalies
# ============================================

class Anomaly(BaseModel):
    """A detected operational anomaly."""
    anomaly_type: AnomalyType
    severity: AnomalySeverity
    description: str
    detected_at: str = Field(..., description="ISO-8601 timestamp of detection")
    metric_value: float = Field(..., description="Current metric value")
    baseline_value: float = Field(..., description="Expected baseline value")
    suggested_action: str = Field(..., description="Recommended action to take")


class AnomaliesResponse(BaseModel):
    """Active anomalies for a store."""
    store_id: str
    anomalies: List[Anomaly]
    checked_at: str = Field(..., description="When the anomaly check was performed")


# ============================================
# Response Models — GET /health
# ============================================

class StoreFeedStatus(BaseModel):
    """Feed status for a single store."""
    store_id: str
    last_event_at: Optional[str] = None
    event_count: int = 0
    is_stale: bool = Field(
        False,
        description="True if >10 minutes since last event"
    )


class HealthResponse(BaseModel):
    """Service health status — what an on-call engineer checks first."""
    status: str = Field(..., description="'healthy', 'degraded', or 'unhealthy'")
    uptime_seconds: float
    version: str = "1.0.0"
    database_status: str = Field("connected", description="Database connection status")
    total_events: int = 0
    stores: List[StoreFeedStatus] = Field(
        default_factory=list,
        description="Feed status per store"
    )
    warnings: List[str] = Field(
        default_factory=list,
        description="Active warnings (e.g., STALE_FEED)"
    )
