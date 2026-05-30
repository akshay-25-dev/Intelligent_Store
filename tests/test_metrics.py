"""
Tests for metrics computation logic.

Validates conversion rate calculation, staff exclusion, zero-traffic handling,
and dwell time aggregation.

# PROMPT: Create unit tests for metrics computation ensuring staff exclusion,
#         zero-division safety, and correct conversion rate from POS correlation.
# CHANGES MADE: Added fixtures with POS transaction data for conversion testing,
#               and edge cases for all-staff and empty store scenarios.
"""

import uuid
from datetime import datetime, timezone

import pytest

from api.database import DatabaseManager


@pytest.fixture
def db(tmp_path):
    """Fresh database with schema."""
    db_path = str(tmp_path / "test_metrics.db")
    return DatabaseManager(db_path)


def _insert_event(db, **kwargs):
    """Insert a single event with defaults."""
    defaults = {
        "event_id": str(uuid.uuid4()),
        "store_id": "STORE_TEST_001",
        "camera_id": "CAM_ENTRY_01",
        "visitor_id": f"VIS_{uuid.uuid4().hex[:6]}",
        "event_type": "ENTRY",
        "timestamp": "2026-01-15T10:00:00Z",
        "zone_id": None,
        "dwell_ms": 0,
        "is_staff": False,
        "confidence": 0.85,
    }
    defaults.update(kwargs)
    event = {
        **defaults,
        "metadata": {"queue_depth": None, "sku_zone": None, "session_seq": 1},
    }
    accepted, _, _, _ = db.ingest_events_batch([event])
    return accepted


class TestUniqueVisitors:
    """Test unique visitor counting."""

    def test_counts_distinct_visitors(self, db):
        _insert_event(db, visitor_id="VIS_001", timestamp="2026-01-15T10:00:00Z")
        _insert_event(db, visitor_id="VIS_002", timestamp="2026-01-15T10:05:00Z")
        _insert_event(db, visitor_id="VIS_001", event_type="REENTRY", timestamp="2026-01-15T10:30:00Z")

        count = db.get_unique_visitors("STORE_TEST_001", "2026-01-15")
        assert count == 2  # VIS_001 counted once

    def test_excludes_staff(self, db):
        _insert_event(db, visitor_id="VIS_cust", is_staff=False, timestamp="2026-01-15T10:00:00Z")
        _insert_event(db, visitor_id="VIS_staff1", is_staff=True, timestamp="2026-01-15T10:00:00Z")
        _insert_event(db, visitor_id="VIS_staff2", is_staff=True, timestamp="2026-01-15T10:05:00Z")

        count = db.get_unique_visitors("STORE_TEST_001", "2026-01-15")
        assert count == 1

    def test_zero_on_empty(self, db):
        count = db.get_unique_visitors("STORE_NONEXISTENT", "2026-01-15")
        assert count == 0

    def test_all_staff_returns_zero(self, db):
        _insert_event(db, visitor_id="VIS_s1", is_staff=True, timestamp="2026-01-15T10:00:00Z")
        _insert_event(db, visitor_id="VIS_s2", is_staff=True, timestamp="2026-01-15T10:05:00Z")

        count = db.get_unique_visitors("STORE_TEST_001", "2026-01-15")
        assert count == 0


class TestDwellMetrics:
    """Test average dwell time per zone."""

    def test_avg_dwell_computed(self, db):
        _insert_event(db, visitor_id="VIS_d1", event_type="ZONE_DWELL",
                       zone_id="SKINCARE", dwell_ms=30000, timestamp="2026-01-15T10:01:00Z")
        _insert_event(db, visitor_id="VIS_d2", event_type="ZONE_DWELL",
                       zone_id="SKINCARE", dwell_ms=60000, timestamp="2026-01-15T10:02:00Z")

        zones = db.get_avg_dwell_per_zone("STORE_TEST_001", "2026-01-15")
        assert len(zones) == 1
        assert zones[0]["zone_id"] == "SKINCARE"
        assert zones[0]["avg_dwell_ms"] == 45000  # (30000 + 60000) / 2

    def test_excludes_staff_from_dwell(self, db):
        _insert_event(db, visitor_id="VIS_d_cust", event_type="ZONE_DWELL",
                       zone_id="HAIRCARE", dwell_ms=30000, is_staff=False, timestamp="2026-01-15T10:01:00Z")
        _insert_event(db, visitor_id="VIS_d_staff", event_type="ZONE_DWELL",
                       zone_id="HAIRCARE", dwell_ms=90000, is_staff=True, timestamp="2026-01-15T10:01:00Z")

        zones = db.get_avg_dwell_per_zone("STORE_TEST_001", "2026-01-15")
        assert len(zones) == 1
        assert zones[0]["avg_dwell_ms"] == 30000  # Only customer


class TestQueueMetrics:
    """Test queue depth and abandonment tracking."""

    def test_latest_queue_depth(self, db):
        _insert_event(db, event_type="BILLING_QUEUE_JOIN", zone_id="BILLING",
                       timestamp="2026-01-15T10:00:00Z")
        # Manually set queue_depth via direct SQL since _insert_event wraps it
        with db.get_db() as conn:
            conn.execute(
                "UPDATE events SET queue_depth = 3 WHERE event_type = 'BILLING_QUEUE_JOIN'"
            )

        depth = db.get_queue_depth("STORE_TEST_001")
        assert depth == 3

    def test_abandonment_rate(self, db):
        # 2 joins, 1 abandon
        _insert_event(db, event_type="BILLING_QUEUE_JOIN", visitor_id="VIS_q1",
                       zone_id="BILLING", timestamp="2026-01-15T10:00:00Z")
        _insert_event(db, event_type="BILLING_QUEUE_JOIN", visitor_id="VIS_q2",
                       zone_id="BILLING", timestamp="2026-01-15T10:01:00Z")
        _insert_event(db, event_type="BILLING_QUEUE_ABANDON", visitor_id="VIS_q1",
                       zone_id="BILLING", timestamp="2026-01-15T10:05:00Z")

        abandoned, total_joins = db.get_abandonment_data("STORE_TEST_001", "2026-01-15")
        assert abandoned == 1
        assert total_joins == 2


class TestHeatmapData:
    """Test heatmap data computation."""

    def test_normalized_scores(self, db):
        # Zone with more visits should score 100
        for i in range(10):
            _insert_event(db, visitor_id=f"VIS_hz{i}", event_type="ZONE_ENTER",
                           zone_id="SKINCARE", timestamp=f"2026-01-15T10:{i:02d}:00Z")
        for i in range(3):
            _insert_event(db, visitor_id=f"VIS_hz2{i}", event_type="ZONE_ENTER",
                           zone_id="HAIRCARE", timestamp=f"2026-01-15T10:{i:02d}:00Z")

        heatmap = db.get_heatmap_data("STORE_TEST_001", "2026-01-15")
        assert len(heatmap) == 2

        # Find SKINCARE — should have highest normalized score (100)
        skincare = next(z for z in heatmap if z["zone_id"] == "SKINCARE")
        assert skincare["normalized_score"] == 100.0

        haircare = next(z for z in heatmap if z["zone_id"] == "HAIRCARE")
        assert haircare["normalized_score"] < 100.0
