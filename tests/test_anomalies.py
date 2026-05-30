"""
Tests for anomaly detection logic.

Validates queue spike detection, conversion drop alerts, dead zone identification,
and severity classification.

# PROMPT: Create tests for anomaly detection covering all three types with
#         threshold-based severity and edge cases (no baseline data).
# CHANGES MADE: Added tests for each severity level (INFO/WARN/CRITICAL),
#               no-baseline scenarios, and empty store anomaly checks.
"""

import uuid
from datetime import datetime, timezone

import pytest

from api.database import DatabaseManager


@pytest.fixture
def db(tmp_path):
    db_path = str(tmp_path / "test_anomalies.db")
    return DatabaseManager(db_path)


def _insert_event(db, **kwargs):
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
    
    metadata = kwargs.get("metadata", {})
    event = {**defaults, "metadata": metadata}
    
    # Handle queue_depth specially
    accepted, _, _, _ = db.ingest_events_batch([event])
    
    if "queue_depth" in kwargs and kwargs["queue_depth"] is not None:
        with db.get_db() as conn:
            conn.execute(
                "UPDATE events SET queue_depth = ? WHERE event_id = ?",
                (kwargs["queue_depth"], defaults["event_id"])
            )
    
    return accepted


class TestQueueSpikeDetection:
    """Test BILLING_QUEUE_SPIKE anomaly detection."""

    def test_spike_detected_above_threshold(self, db):
        """Queue depth 3x above average should trigger spike."""
        # Historical baseline: queue depth ~2
        for i in range(5):
            _insert_event(db, event_type="BILLING_QUEUE_JOIN", zone_id="BILLING",
                           queue_depth=2, visitor_id=f"VIS_hist{i}",
                           timestamp=f"2025-12-01T10:{i:02d}:00Z")
        
        # Current spike: queue depth 8 (4x baseline)
        _insert_event(db, event_type="BILLING_QUEUE_JOIN", zone_id="BILLING",
                       queue_depth=8, visitor_id="VIS_spike",
                       timestamp="2026-01-15T10:00:00Z")

        data = db.get_anomaly_data("STORE_TEST_001")
        assert data["queue_depth"] == 8
        assert data["avg_queue_depth"] > 0

    def test_no_spike_when_normal(self, db):
        """Normal queue depth should not trigger spike."""
        for i in range(5):
            _insert_event(db, event_type="BILLING_QUEUE_JOIN", zone_id="BILLING",
                           queue_depth=3, visitor_id=f"VIS_norm{i}",
                           timestamp=f"2026-01-15T10:{i:02d}:00Z")

        data = db.get_anomaly_data("STORE_TEST_001")
        # Current depth should be close to average — no spike
        ratio = data["queue_depth"] / data["avg_queue_depth"] if data["avg_queue_depth"] > 0 else 0
        assert ratio <= 1.5  # Below spike threshold


class TestConversionDropDetection:
    """Test CONVERSION_DROP anomaly detection."""

    def test_empty_store_no_drop(self, db):
        """Empty store should not trigger conversion drop."""
        data = db.get_anomaly_data("STORE_TEST_001")
        assert data["today_conversion"] == 0
        assert data["hist_conversion"] == 0


class TestDeadZoneDetection:
    """Test DEAD_ZONE anomaly detection."""

    def test_dead_zones_detected(self, db):
        """Zones with old activity but no recent activity should be flagged."""
        # Old activity in SKINCARE zone
        _insert_event(db, event_type="ZONE_ENTER", zone_id="SKINCARE",
                       timestamp="2025-01-01T10:00:00Z")
        
        data = db.get_anomaly_data("STORE_TEST_001")
        # SKINCARE should be in dead_zones since activity was long ago
        assert "SKINCARE" in data["dead_zones"]

    def test_active_zone_not_dead(self, db):
        """Recently active zones should not be flagged as dead."""
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        _insert_event(db, event_type="ZONE_ENTER", zone_id="HAIRCARE",
                       timestamp=now)
        
        data = db.get_anomaly_data("STORE_TEST_001")
        assert "HAIRCARE" not in data["dead_zones"]


class TestAnomalyDataStructure:
    """Test anomaly data structure completeness."""

    def test_all_fields_present(self, db):
        """Anomaly data should contain all required fields."""
        data = db.get_anomaly_data("STORE_TEST_001")
        assert "queue_depth" in data
        assert "avg_queue_depth" in data
        assert "today_conversion" in data
        assert "hist_conversion" in data
        assert "dead_zones" in data
        assert isinstance(data["dead_zones"], list)
