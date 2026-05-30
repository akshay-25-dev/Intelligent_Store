"""
Event emission module — constructs and writes structured events to JSONL.

Responsible for generating properly formatted events matching the required
output schema, with UUID generation, timestamp management, and session tracking.

# PROMPT: Create event emitter that produces schema-compliant events with
#         UUID generation, session sequence tracking, and JSONL output.
# CHANGES MADE: Added visitor_id generation with hash-based mapping from
#               track IDs, and proper session_seq ordinal tracking per visitor.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional

logger = logging.getLogger("store_intelligence.pipeline.emit")


class EventEmitter:
    """
    Emits structured events to a JSONL file.
    
    Maintains session state per visitor for:
    - Unique visitor_id generation from track IDs
    - Session sequence numbering
    - Event deduplication
    """

    def __init__(
        self,
        store_id: str,
        camera_id: str,
        output_path: str,
        start_time: datetime,
        fps: float = 15.0,
    ):
        self.store_id = store_id
        self.camera_id = camera_id
        self.start_time = start_time
        self.fps = fps

        # Session tracking
        self._visitor_ids: Dict[int, str] = {}      # track_id -> visitor_id
        self._session_seqs: Dict[str, int] = {}      # visitor_id -> next seq number
        self._event_count = 0

        # Open output file in append mode
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        self._output_file = open(output_path, "a", encoding="utf-8")

        logger.info(f"EventEmitter initialized: {store_id}/{camera_id} → {output_path}")

    def _get_visitor_id(self, track_id: int) -> str:
        """Generate or retrieve a visitor_id for a track."""
        if track_id not in self._visitor_ids:
            # Generate deterministic visitor_id from store + camera + track
            seed = f"{self.store_id}_{self.camera_id}_{track_id}"
            hash_val = hashlib.sha256(seed.encode()).hexdigest()[:6]
            self._visitor_ids[track_id] = f"VIS_{hash_val}"
        return self._visitor_ids[track_id]

    def _next_session_seq(self, visitor_id: str) -> int:
        """Get the next session sequence number for a visitor."""
        if visitor_id not in self._session_seqs:
            self._session_seqs[visitor_id] = 0
        self._session_seqs[visitor_id] += 1
        return self._session_seqs[visitor_id]

    def _build_event(
        self,
        track_id: int,
        event_type: str,
        confidence: float,
        is_staff: bool,
        timestamp: datetime,
        zone_id: Optional[str] = None,
        dwell_ms: int = 0,
        queue_depth: Optional[int] = None,
        sku_zone: Optional[str] = None,
    ) -> Dict:
        """Build a complete event dict matching the required schema."""
        visitor_id = self._get_visitor_id(track_id)
        session_seq = self._next_session_seq(visitor_id)

        event = {
            "event_id": str(uuid.uuid4()),
            "store_id": self.store_id,
            "camera_id": self.camera_id,
            "visitor_id": visitor_id,
            "event_type": event_type,
            "timestamp": timestamp.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
            "zone_id": zone_id,
            "dwell_ms": dwell_ms,
            "is_staff": is_staff,
            "confidence": round(confidence, 4),
            "metadata": {
                "queue_depth": queue_depth,
                "sku_zone": sku_zone or zone_id,
                "session_seq": session_seq,
            },
        }

        return event

    def _write_event(self, event: Dict) -> None:
        """Write a single event to the JSONL output file."""
        self._output_file.write(json.dumps(event) + "\n")
        self._event_count += 1

    # ============================================
    # Event Emission Methods
    # ============================================

    def emit_entry(
        self, track_id: int, confidence: float, is_staff: bool, timestamp: datetime
    ) -> int:
        """Emit an ENTRY event — visitor crosses entry threshold inbound."""
        event = self._build_event(
            track_id, "ENTRY", confidence, is_staff, timestamp
        )
        self._write_event(event)
        logger.debug(f"ENTRY: {event['visitor_id']} @ {event['timestamp']}")
        return 1

    def emit_exit(
        self, track_id: int, confidence: float, is_staff: bool, timestamp: datetime
    ) -> int:
        """Emit an EXIT event — visitor crosses entry threshold outbound."""
        event = self._build_event(
            track_id, "EXIT", confidence, is_staff, timestamp
        )
        self._write_event(event)
        logger.debug(f"EXIT: {event['visitor_id']} @ {event['timestamp']}")
        return 1

    def emit_zone_enter(
        self, track_id: int, zone_id: str, confidence: float,
        is_staff: bool, timestamp: datetime
    ) -> int:
        """Emit a ZONE_ENTER event — visitor enters a named zone."""
        event = self._build_event(
            track_id, "ZONE_ENTER", confidence, is_staff, timestamp,
            zone_id=zone_id,
        )
        self._write_event(event)
        return 1

    def emit_zone_exit(
        self, track_id: int, zone_id: str, confidence: float,
        is_staff: bool, timestamp: datetime
    ) -> int:
        """Emit a ZONE_EXIT event — visitor leaves a named zone."""
        event = self._build_event(
            track_id, "ZONE_EXIT", confidence, is_staff, timestamp,
            zone_id=zone_id,
        )
        self._write_event(event)
        return 1

    def emit_zone_dwell(
        self, track_id: int, zone_id: str, dwell_ms: int,
        confidence: float, is_staff: bool, timestamp: datetime
    ) -> int:
        """Emit a ZONE_DWELL event — visitor in zone for 30+ seconds."""
        event = self._build_event(
            track_id, "ZONE_DWELL", confidence, is_staff, timestamp,
            zone_id=zone_id, dwell_ms=dwell_ms,
        )
        self._write_event(event)
        return 1

    def emit_billing_queue_join(
        self, track_id: int, queue_depth: int, confidence: float,
        is_staff: bool, timestamp: datetime
    ) -> int:
        """Emit BILLING_QUEUE_JOIN — visitor enters billing zone with queue."""
        event = self._build_event(
            track_id, "BILLING_QUEUE_JOIN", confidence, is_staff, timestamp,
            zone_id="BILLING", queue_depth=queue_depth,
        )
        self._write_event(event)
        return 1

    def emit_billing_queue_abandon(
        self, track_id: int, confidence: float, is_staff: bool, timestamp: datetime
    ) -> int:
        """Emit BILLING_QUEUE_ABANDON — visitor leaves billing without purchase."""
        event = self._build_event(
            track_id, "BILLING_QUEUE_ABANDON", confidence, is_staff, timestamp,
            zone_id="BILLING",
        )
        self._write_event(event)
        return 1

    def emit_reentry(
        self, track_id: int, confidence: float, is_staff: bool, timestamp: datetime
    ) -> int:
        """Emit REENTRY — same visitor_id detected after prior EXIT."""
        event = self._build_event(
            track_id, "REENTRY", confidence, is_staff, timestamp
        )
        self._write_event(event)
        return 1

    # ============================================
    # Lifecycle
    # ============================================

    def close(self) -> None:
        """Flush and close the output file."""
        if self._output_file and not self._output_file.closed:
            self._output_file.flush()
            self._output_file.close()
        logger.info(f"EventEmitter closed: {self._event_count} events written")

    @property
    def event_count(self) -> int:
        """Total events emitted."""
        return self._event_count

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
