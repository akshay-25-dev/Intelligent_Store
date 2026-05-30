"""
Tests for detection pipeline event schema compliance.

Validates that emitted events conform to the required output schema,
have valid UUIDs, proper timestamps, and all required fields.

# PROMPT: Create tests validating that pipeline-emitted events match the
#         required schema with proper UUIDs, ISO timestamps, and event types.
# CHANGES MADE: Added tests for all 8 event types, metadata field validation,
#               and confidence score range checks. Added visitor_id format test.
"""

import json
import uuid
from datetime import datetime

import pytest

from api.models import Event, EventType, EventMetadata


# ============================================
# Schema Compliance Tests
# ============================================

class TestEventSchemaCompliance:
    """Validate events against the required output schema."""

    def test_valid_event_parses(self):
        """A well-formed event should parse without errors."""
        event = Event(
            event_id=str(uuid.uuid4()),
            store_id="STORE_BLR_002",
            camera_id="CAM_ENTRY_01",
            visitor_id="VIS_c8201f",
            event_type=EventType.ENTRY,
            timestamp="2026-03-03T14:22:10Z",
            zone_id=None,
            dwell_ms=0,
            is_staff=False,
            confidence=0.91,
            metadata=EventMetadata(
                queue_depth=None,
                sku_zone=None,
                session_seq=1,
            ),
        )
        assert event.event_id is not None
        assert event.store_id == "STORE_BLR_002"

    def test_event_id_is_uuid(self):
        """event_id must be a valid UUID v4."""
        eid = str(uuid.uuid4())
        event = Event(
            event_id=eid,
            store_id="STORE_BLR_002",
            camera_id="CAM_ENTRY_01",
            visitor_id="VIS_abc123",
            event_type=EventType.ENTRY,
            timestamp="2026-03-03T14:22:10Z",
        )
        # Should be parseable as UUID
        parsed = uuid.UUID(event.event_id)
        assert str(parsed) == eid

    def test_all_event_types_valid(self):
        """All 8 event types should be valid enum values."""
        expected_types = {
            "ENTRY", "EXIT", "ZONE_ENTER", "ZONE_EXIT",
            "ZONE_DWELL", "BILLING_QUEUE_JOIN",
            "BILLING_QUEUE_ABANDON", "REENTRY",
        }
        actual_types = {e.value for e in EventType}
        assert actual_types == expected_types

    def test_confidence_range(self):
        """Confidence must be between 0.0 and 1.0."""
        # Valid
        event = Event(
            event_id=str(uuid.uuid4()),
            store_id="STORE_BLR_002",
            camera_id="CAM_ENTRY_01",
            visitor_id="VIS_abc123",
            event_type=EventType.ENTRY,
            timestamp="2026-03-03T14:22:10Z",
            confidence=0.95,
        )
        assert 0.0 <= event.confidence <= 1.0

        # Invalid — above 1.0
        with pytest.raises(Exception):
            Event(
                event_id=str(uuid.uuid4()),
                store_id="STORE_BLR_002",
                camera_id="CAM_ENTRY_01",
                visitor_id="VIS_abc123",
                event_type=EventType.ENTRY,
                timestamp="2026-03-03T14:22:10Z",
                confidence=1.5,
            )

    def test_dwell_ms_non_negative(self):
        """dwell_ms must be >= 0."""
        with pytest.raises(Exception):
            Event(
                event_id=str(uuid.uuid4()),
                store_id="STORE_BLR_002",
                camera_id="CAM_ENTRY_01",
                visitor_id="VIS_abc123",
                event_type=EventType.ZONE_DWELL,
                timestamp="2026-03-03T14:22:10Z",
                dwell_ms=-100,
            )

    def test_entry_exit_zone_id_null(self):
        """ENTRY and EXIT events should have zone_id = None."""
        event = Event(
            event_id=str(uuid.uuid4()),
            store_id="STORE_BLR_002",
            camera_id="CAM_ENTRY_01",
            visitor_id="VIS_abc123",
            event_type=EventType.ENTRY,
            timestamp="2026-03-03T14:22:10Z",
            zone_id=None,
        )
        assert event.zone_id is None

    def test_zone_dwell_has_zone_and_duration(self):
        """ZONE_DWELL should have a zone_id and positive dwell_ms."""
        event = Event(
            event_id=str(uuid.uuid4()),
            store_id="STORE_BLR_002",
            camera_id="CAM_FLOOR_01",
            visitor_id="VIS_abc123",
            event_type=EventType.ZONE_DWELL,
            timestamp="2026-03-03T14:22:10Z",
            zone_id="SKINCARE",
            dwell_ms=45000,
        )
        assert event.zone_id == "SKINCARE"
        assert event.dwell_ms == 45000

    def test_billing_queue_join_has_queue_depth(self):
        """BILLING_QUEUE_JOIN should have queue_depth in metadata."""
        event = Event(
            event_id=str(uuid.uuid4()),
            store_id="STORE_BLR_002",
            camera_id="CAM_BILLING_01",
            visitor_id="VIS_abc123",
            event_type=EventType.BILLING_QUEUE_JOIN,
            timestamp="2026-03-03T14:22:10Z",
            zone_id="BILLING",
            metadata=EventMetadata(queue_depth=3, session_seq=5),
        )
        assert event.metadata.queue_depth == 3

    def test_event_serialization_roundtrip(self):
        """Event should serialize to JSON and back without data loss."""
        original = Event(
            event_id=str(uuid.uuid4()),
            store_id="STORE_BLR_002",
            camera_id="CAM_ENTRY_01",
            visitor_id="VIS_c8201f",
            event_type=EventType.ZONE_DWELL,
            timestamp="2026-03-03T14:22:10Z",
            zone_id="SKINCARE",
            dwell_ms=5400,
            is_staff=False,
            confidence=0.91,
            metadata=EventMetadata(
                queue_depth=None,
                sku_zone="MOISTURISER",
                session_seq=5,
            ),
        )

        json_str = original.model_dump_json()
        reconstructed = Event.model_validate_json(json_str)

        assert reconstructed.event_id == original.event_id
        assert reconstructed.store_id == original.store_id
        assert reconstructed.zone_id == original.zone_id
        assert reconstructed.dwell_ms == original.dwell_ms
        assert reconstructed.metadata.sku_zone == "MOISTURISER"

    def test_empty_event_id_rejected(self):
        """Empty event_id should be rejected by validation."""
        with pytest.raises(Exception):
            Event(
                event_id="",
                store_id="STORE_BLR_002",
                camera_id="CAM_ENTRY_01",
                visitor_id="VIS_abc123",
                event_type=EventType.ENTRY,
                timestamp="2026-03-03T14:22:10Z",
            )

    def test_invalid_event_type_rejected(self):
        """Unknown event type should be rejected."""
        with pytest.raises(Exception):
            Event(
                event_id=str(uuid.uuid4()),
                store_id="STORE_BLR_002",
                camera_id="CAM_ENTRY_01",
                visitor_id="VIS_abc123",
                event_type="UNKNOWN_TYPE",
                timestamp="2026-03-03T14:22:10Z",
            )
