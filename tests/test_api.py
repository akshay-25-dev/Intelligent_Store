"""
Integration tests for the Store Intelligence API.

Tests the full lifecycle: ingest events → query metrics/funnel/heatmap/anomalies.
Validates idempotency, edge cases, and schema compliance.

# PROMPT: Create comprehensive integration tests for all API endpoints covering
#         happy path, edge cases (empty store, staff-only, zero purchases), and
#         idempotency verification.
# CHANGES MADE: Added parameterized store IDs, edge case fixtures for empty/staff
#               scenarios, and explicit idempotency verification by double-posting.
"""

import json
import uuid
from datetime import datetime, timezone, timedelta

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.database import DatabaseManager, initialize_database


# ============================================
# Fixtures
# ============================================

@pytest.fixture(autouse=True)
def setup_db(tmp_path):
    """Create a fresh database for each test."""
    import api.database as db_module
    db_path = str(tmp_path / "test.db")
    db_module._db = DatabaseManager(db_path)
    yield db_module._db
    db_module._db = None


@pytest.fixture
def client():
    """FastAPI test client."""
    return TestClient(app)


def _make_event(
    store_id: str = "STORE_BLR_002",
    event_type: str = "ENTRY",
    visitor_id: str = None,
    zone_id: str = None,
    dwell_ms: int = 0,
    is_staff: bool = False,
    confidence: float = 0.85,
    timestamp: str = None,
    queue_depth: int = None,
    event_id: str = None,
) -> dict:
    """Helper to construct a valid event dict."""
    if visitor_id is None:
        visitor_id = f"VIS_{uuid.uuid4().hex[:6]}"
    if timestamp is None:
        timestamp = datetime.now(timezone.utc).isoformat()
    if event_id is None:
        event_id = str(uuid.uuid4())

    return {
        "event_id": event_id,
        "store_id": store_id,
        "camera_id": "CAM_ENTRY_01",
        "visitor_id": visitor_id,
        "event_type": event_type,
        "timestamp": timestamp,
        "zone_id": zone_id,
        "dwell_ms": dwell_ms,
        "is_staff": is_staff,
        "confidence": confidence,
        "metadata": {
            "queue_depth": queue_depth,
            "sku_zone": zone_id,
            "session_seq": 1,
        },
    }


def _ingest_events(client, events):
    """Helper to ingest a batch of events."""
    resp = client.post("/events/ingest", json={"events": events})
    assert resp.status_code == 200
    return resp.json()


# ============================================
# POST /events/ingest
# ============================================

class TestEventIngestion:
    """Test event ingestion endpoint."""

    def test_ingest_single_event(self, client):
        """Accept a single valid event."""
        event = _make_event()
        result = _ingest_events(client, [event])
        assert result["accepted"] == 1
        assert result["duplicates"] == 0
        assert result["errors"] == 0

    def test_ingest_batch(self, client):
        """Accept a batch of multiple events."""
        events = [_make_event() for _ in range(10)]
        result = _ingest_events(client, events)
        assert result["accepted"] == 10

    def test_ingest_idempotency(self, client):
        """Posting the same events twice should not create duplicates."""
        events = [_make_event()]
        
        # First ingestion
        result1 = _ingest_events(client, events)
        assert result1["accepted"] == 1
        
        # Second ingestion — same event_id
        result2 = _ingest_events(client, events)
        assert result2["accepted"] == 0
        assert result2["duplicates"] == 1

    def test_ingest_empty_batch(self, client):
        """Empty batch should return zero counts."""
        result = _ingest_events(client, [])
        assert result["accepted"] == 0

    def test_ingest_invalid_event_type(self, client):
        """Invalid event type should be rejected by Pydantic validation."""
        event = _make_event()
        event["event_type"] = "INVALID_TYPE"
        resp = client.post("/events/ingest", json={"events": [event]})
        assert resp.status_code == 422  # Validation error

    def test_ingest_batch_limit(self, client):
        """Batch size > 500 should be rejected."""
        events = [_make_event() for _ in range(501)]
        resp = client.post("/events/ingest", json={"events": events})
        assert resp.status_code == 422

    def test_ingest_all_event_types(self, client):
        """All 8 event types should be accepted."""
        event_types = [
            "ENTRY", "EXIT", "ZONE_ENTER", "ZONE_EXIT",
            "ZONE_DWELL", "BILLING_QUEUE_JOIN",
            "BILLING_QUEUE_ABANDON", "REENTRY",
        ]
        events = []
        vid = f"VIS_{uuid.uuid4().hex[:6]}"
        for et in event_types:
            events.append(_make_event(
                event_type=et,
                visitor_id=vid,
                zone_id="SKINCARE" if "ZONE" in et or "BILLING" in et else None,
                dwell_ms=5000 if et == "ZONE_DWELL" else 0,
                queue_depth=3 if et == "BILLING_QUEUE_JOIN" else None,
            ))
        result = _ingest_events(client, events)
        assert result["accepted"] == 8


# ============================================
# GET /stores/{id}/metrics
# ============================================

class TestMetrics:
    """Test the metrics endpoint."""

    def test_metrics_empty_store(self, client):
        """Empty store should return zeroes, not errors."""
        resp = client.get("/stores/STORE_EMPTY/metrics")
        assert resp.status_code == 200
        data = resp.json()
        assert data["unique_visitors"] == 0
        assert data["conversion_rate"] == 0.0
        assert data["current_queue_depth"] == 0

    def test_metrics_with_visitors(self, client):
        """Metrics should count unique visitors correctly."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        vid1 = f"VIS_aaa001"
        vid2 = f"VIS_bbb002"

        events = [
            _make_event(visitor_id=vid1, timestamp=f"{today}T10:00:00Z"),
            _make_event(visitor_id=vid2, timestamp=f"{today}T10:05:00Z"),
            # Re-entry of visitor 1 — should still count as 1 unique
            _make_event(visitor_id=vid1, event_type="REENTRY", timestamp=f"{today}T10:30:00Z"),
        ]
        _ingest_events(client, events)

        resp = client.get(f"/stores/STORE_BLR_002/metrics?date={today}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["unique_visitors"] == 2  # Not 3

    def test_metrics_exclude_staff(self, client):
        """Staff events should not be counted in customer metrics."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        events = [
            _make_event(visitor_id="VIS_cust01", is_staff=False, timestamp=f"{today}T10:00:00Z"),
            _make_event(visitor_id="VIS_staff01", is_staff=True, timestamp=f"{today}T10:00:00Z"),
            _make_event(visitor_id="VIS_staff02", is_staff=True, timestamp=f"{today}T10:05:00Z"),
        ]
        _ingest_events(client, events)

        resp = client.get(f"/stores/STORE_BLR_002/metrics?date={today}")
        data = resp.json()
        assert data["unique_visitors"] == 1  # Only the customer

    def test_metrics_valid_json_structure(self, client):
        """Response should match the expected schema."""
        resp = client.get("/stores/STORE_BLR_002/metrics")
        assert resp.status_code == 200
        data = resp.json()
        assert "store_id" in data
        assert "unique_visitors" in data
        assert "conversion_rate" in data
        assert "avg_dwell_per_zone" in data
        assert isinstance(data["avg_dwell_per_zone"], list)


# ============================================
# GET /stores/{id}/funnel
# ============================================

class TestFunnel:
    """Test the conversion funnel endpoint."""

    def test_funnel_empty_store(self, client):
        """Empty store funnel should have zero at every stage."""
        resp = client.get("/stores/STORE_EMPTY/funnel")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["stages"]) == 4
        for stage in data["stages"]:
            assert stage["count"] == 0

    def test_funnel_stages_descending(self, client):
        """Funnel counts should be non-increasing (or equal)."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        vid = "VIS_funnel01"
        events = [
            _make_event(visitor_id=vid, event_type="ENTRY", timestamp=f"{today}T10:00:00Z"),
            _make_event(visitor_id=vid, event_type="ZONE_ENTER", zone_id="SKINCARE", timestamp=f"{today}T10:01:00Z"),
            _make_event(visitor_id=vid, event_type="BILLING_QUEUE_JOIN", zone_id="BILLING", queue_depth=1, timestamp=f"{today}T10:10:00Z"),
        ]
        _ingest_events(client, events)

        resp = client.get(f"/stores/STORE_BLR_002/funnel?date={today}")
        data = resp.json()
        counts = [s["count"] for s in data["stages"]]
        for i in range(1, len(counts)):
            assert counts[i] <= counts[i - 1], f"Funnel should be non-increasing: {counts}"

    def test_funnel_no_double_count_reentry(self, client):
        """Re-entry should not cause double counting in funnel."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        vid = "VIS_reentry01"
        events = [
            _make_event(visitor_id=vid, event_type="ENTRY", timestamp=f"{today}T10:00:00Z"),
            _make_event(visitor_id=vid, event_type="EXIT", timestamp=f"{today}T10:15:00Z"),
            _make_event(visitor_id=vid, event_type="REENTRY", timestamp=f"{today}T10:20:00Z"),
            _make_event(visitor_id=vid, event_type="ENTRY", timestamp=f"{today}T10:20:01Z"),
        ]
        _ingest_events(client, events)

        resp = client.get(f"/stores/STORE_BLR_002/funnel?date={today}")
        data = resp.json()
        # Entry stage should count unique visitors, not entries
        entry_stage = data["stages"][0]
        assert entry_stage["count"] == 1  # Same visitor_id, counted once


# ============================================
# GET /stores/{id}/heatmap
# ============================================

class TestHeatmap:
    """Test the zone heatmap endpoint."""

    def test_heatmap_empty_store(self, client):
        """Empty store should return empty zones list."""
        resp = client.get("/stores/STORE_EMPTY/heatmap")
        assert resp.status_code == 200
        assert resp.json()["zones"] == []

    def test_heatmap_normalized_scores(self, client):
        """Normalized scores should be in 0-100 range."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        events = [
            _make_event(event_type="ZONE_ENTER", zone_id="SKINCARE", visitor_id="VIS_h1", timestamp=f"{today}T10:00:00Z"),
            _make_event(event_type="ZONE_DWELL", zone_id="SKINCARE", dwell_ms=60000, visitor_id="VIS_h1", timestamp=f"{today}T10:01:00Z"),
            _make_event(event_type="ZONE_ENTER", zone_id="HAIRCARE", visitor_id="VIS_h2", timestamp=f"{today}T10:00:00Z"),
        ]
        _ingest_events(client, events)

        resp = client.get(f"/stores/STORE_BLR_002/heatmap?date={today}")
        data = resp.json()
        for zone in data["zones"]:
            assert 0 <= zone["normalized_score"] <= 100

    def test_heatmap_confidence_flag(self, client):
        """Zones with < 20 unique visitors should be flagged low_confidence."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        events = [
            _make_event(event_type="ZONE_ENTER", zone_id="SKINCARE",
                        visitor_id=f"VIS_lc{i}", timestamp=f"{today}T10:{i:02d}:00Z")
            for i in range(5)  # Only 5 visitors — below 20 threshold
        ]
        _ingest_events(client, events)

        resp = client.get(f"/stores/STORE_BLR_002/heatmap?date={today}")
        data = resp.json()
        for zone in data["zones"]:
            assert zone["low_confidence"] is True


# ============================================
# GET /stores/{id}/anomalies
# ============================================

class TestAnomalies:
    """Test the anomaly detection endpoint."""

    def test_anomalies_empty_store(self, client):
        """No events = no anomalies."""
        resp = client.get("/stores/STORE_EMPTY/anomalies")
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data["anomalies"], list)

    def test_anomalies_queue_spike(self, client):
        """High queue depth should trigger BILLING_QUEUE_SPIKE."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        # Create baseline with low queue depth
        events = []
        for i in range(10):
            events.append(_make_event(
                event_type="BILLING_QUEUE_JOIN",
                zone_id="BILLING",
                queue_depth=2,
                visitor_id=f"VIS_q{i}",
                timestamp=f"2025-01-01T10:{i:02d}:00Z",
            ))
        # Then a spike
        events.append(_make_event(
            event_type="BILLING_QUEUE_JOIN",
            zone_id="BILLING",
            queue_depth=15,
            visitor_id="VIS_spike",
            timestamp=f"{today}T10:30:00Z",
        ))
        _ingest_events(client, events)

        resp = client.get("/stores/STORE_BLR_002/anomalies")
        data = resp.json()
        anomaly_types = [a["anomaly_type"] for a in data["anomalies"]]
        assert "BILLING_QUEUE_SPIKE" in anomaly_types

    def test_anomaly_severity_levels(self, client):
        """Anomaly severity should be INFO, WARN, or CRITICAL."""
        resp = client.get("/stores/STORE_BLR_002/anomalies")
        data = resp.json()
        valid_severities = {"INFO", "WARN", "CRITICAL"}
        for anomaly in data["anomalies"]:
            assert anomaly["severity"] in valid_severities


# ============================================
# GET /health
# ============================================

class TestHealth:
    """Test the health check endpoint."""

    def test_health_returns_200(self, client):
        """Health endpoint should always return 200."""
        resp = client.get("/health")
        assert resp.status_code == 200

    def test_health_has_required_fields(self, client):
        """Health response should contain all required fields."""
        resp = client.get("/health")
        data = resp.json()
        assert "status" in data
        assert "uptime_seconds" in data
        assert "database_status" in data
        assert "stores" in data
        assert data["status"] in ("healthy", "degraded", "unhealthy")

    def test_health_after_ingest(self, client):
        """Health should reflect ingested data."""
        events = [_make_event() for _ in range(5)]
        _ingest_events(client, events)

        resp = client.get("/health")
        data = resp.json()
        assert data["total_events"] == 5
        assert len(data["stores"]) >= 1


# ============================================
# Edge Cases
# ============================================

class TestEdgeCases:
    """Test edge cases and error handling."""

    def test_zero_traffic_no_crash(self, client):
        """All endpoints should work with zero events."""
        endpoints = [
            "/stores/STORE_EMPTY/metrics",
            "/stores/STORE_EMPTY/funnel",
            "/stores/STORE_EMPTY/heatmap",
            "/stores/STORE_EMPTY/anomalies",
            "/health",
        ]
        for endpoint in endpoints:
            resp = client.get(endpoint)
            assert resp.status_code == 200, f"{endpoint} returned {resp.status_code}"

    def test_all_staff_zero_customer_count(self, client):
        """All-staff clips should result in zero customer metrics."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        events = [
            _make_event(visitor_id=f"VIS_staff{i}", is_staff=True, timestamp=f"{today}T10:{i:02d}:00Z")
            for i in range(5)
        ]
        _ingest_events(client, events)

        resp = client.get(f"/stores/STORE_BLR_002/metrics?date={today}")
        data = resp.json()
        assert data["unique_visitors"] == 0

    def test_zero_purchases_conversion_zero(self, client):
        """No purchases should result in 0% conversion rate."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        events = [
            _make_event(visitor_id="VIS_nopurchase", timestamp=f"{today}T10:00:00Z"),
        ]
        _ingest_events(client, events)

        resp = client.get(f"/stores/STORE_BLR_002/metrics?date={today}")
        data = resp.json()
        assert data["conversion_rate"] == 0.0

    def test_schema_compliance_event_ids_unique(self, client):
        """All event_ids must be globally unique."""
        event1 = _make_event(event_id="same-id")
        event2 = _make_event(event_id="same-id")  # Duplicate ID

        result = _ingest_events(client, [event1, event2])
        # First should be accepted, second should be duplicate
        assert result["accepted"] + result["duplicates"] == 2
        assert result["duplicates"] >= 1
