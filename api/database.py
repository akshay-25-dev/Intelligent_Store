"""
SQLite database layer for the Store Intelligence API.

Handles schema creation, connection management, and provides 
data-access functions used by all endpoint modules.

Design Decision: SQLite over PostgreSQL
- No additional Docker service required
- Sufficient for the scale of this challenge (thousands of events, not millions)
- Zero-config: database file created on first startup
- Documented in CHOICES.md

# PROMPT: Create a production-quality SQLite database layer with proper schema,
#         indexes, and idempotent operations for the Store Intelligence system.
# CHANGES MADE: Added WAL mode for concurrent reads, proper indexes for all
#               query patterns, and idempotent upsert for event deduplication.
"""

from __future__ import annotations

import csv
import json
import logging
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional, Tuple

logger = logging.getLogger("store_intelligence.database")

# ============================================
# Configuration
# ============================================

DATABASE_PATH = os.environ.get("DATABASE_PATH", "data/store_intelligence.db")
POS_DATA_PATH = os.environ.get("POS_DATA_PATH", "data/pos_transactions.csv")
STORE_LAYOUT_PATH = os.environ.get("STORE_LAYOUT_PATH", "data/store_layout.json")


# ============================================
# Schema Definitions
# ============================================

SCHEMA_SQL = """
-- Events table: core storage for all detection pipeline events
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    store_id TEXT NOT NULL,
    camera_id TEXT NOT NULL,
    visitor_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    zone_id TEXT,
    dwell_ms INTEGER DEFAULT 0,
    is_staff INTEGER DEFAULT 0,
    confidence REAL DEFAULT 0.0,
    queue_depth INTEGER,
    sku_zone TEXT,
    session_seq INTEGER,
    created_at TEXT DEFAULT (datetime('now'))
);

-- POS transactions for conversion rate correlation
CREATE TABLE IF NOT EXISTS pos_transactions (
    transaction_id TEXT PRIMARY KEY,
    store_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    basket_value_inr REAL NOT NULL
);

-- Store layout / zone definitions
CREATE TABLE IF NOT EXISTS store_layouts (
    store_id TEXT PRIMARY KEY,
    layout_json TEXT NOT NULL
);

-- Performance indexes for common query patterns
CREATE INDEX IF NOT EXISTS idx_events_store_id ON events(store_id);
CREATE INDEX IF NOT EXISTS idx_events_store_type ON events(store_id, event_type);
CREATE INDEX IF NOT EXISTS idx_events_store_timestamp ON events(store_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_events_visitor ON events(visitor_id);
CREATE INDEX IF NOT EXISTS idx_events_store_visitor ON events(store_id, visitor_id);
CREATE INDEX IF NOT EXISTS idx_events_zone ON events(store_id, zone_id);
CREATE INDEX IF NOT EXISTS idx_events_staff ON events(store_id, is_staff);
CREATE INDEX IF NOT EXISTS idx_pos_store ON pos_transactions(store_id);
CREATE INDEX IF NOT EXISTS idx_pos_store_timestamp ON pos_transactions(store_id, timestamp);
"""


# ============================================
# Database Manager
# ============================================

class DatabaseManager:
    """
    Manages SQLite connections with WAL mode for concurrent read access.
    Thread-safe via connection-per-request pattern.
    """

    def __init__(self, db_path: str = DATABASE_PATH):
        self.db_path = db_path
        self._startup_time = datetime.now(timezone.utc)
        self._ensure_directory()
        self._initialize_schema()
        logger.info(f"Database initialized at {self.db_path}")

    def _ensure_directory(self) -> None:
        """Ensure the database directory exists."""
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

    def _get_connection(self) -> sqlite3.Connection:
        """Create a new connection with optimal settings."""
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")       # Write-ahead logging for concurrency
        conn.execute("PRAGMA synchronous=NORMAL")      # Balance speed vs durability
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")       # Wait up to 5s on lock
        conn.row_factory = sqlite3.Row                 # Return dicts instead of tuples
        return conn

    @contextmanager
    def get_db(self) -> Generator[sqlite3.Connection, None, None]:
        """Context manager for database connections."""
        conn = self._get_connection()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _initialize_schema(self) -> None:
        """Create tables and indexes if they don't exist."""
        with self.get_db() as conn:
            conn.executescript(SCHEMA_SQL)
        logger.info("Database schema initialized")

    @property
    def uptime_seconds(self) -> float:
        """Seconds since database was initialized."""
        return (datetime.now(timezone.utc) - self._startup_time).total_seconds()

    # ============================================
    # Event Operations
    # ============================================

    def ingest_events(self, events: List[Dict[str, Any]]) -> Tuple[int, int, int, List[Dict]]:
        """
        Ingest a batch of events. Idempotent — duplicate event_ids are skipped.
        
        Returns: (accepted, duplicates, errors, error_details)
        """
        accepted = 0
        duplicates = 0
        errors = 0
        error_details = []

        with self.get_db() as conn:
            for event in events:
                try:
                    # Extract metadata fields
                    metadata = event.get("metadata") or {}
                    queue_depth = metadata.get("queue_depth")
                    sku_zone = metadata.get("sku_zone")
                    session_seq = metadata.get("session_seq")

                    conn.execute(
                        """
                        INSERT OR IGNORE INTO events 
                        (event_id, store_id, camera_id, visitor_id, event_type, 
                         timestamp, zone_id, dwell_ms, is_staff, confidence,
                         queue_depth, sku_zone, session_seq)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            event["event_id"],
                            event["store_id"],
                            event["camera_id"],
                            event["visitor_id"],
                            event["event_type"],
                            event["timestamp"],
                            event.get("zone_id"),
                            event.get("dwell_ms", 0),
                            1 if event.get("is_staff", False) else 0,
                            event.get("confidence", 0.0),
                            queue_depth,
                            sku_zone,
                            session_seq,
                        )
                    )

                    if conn.total_changes > 0:
                        # Check if row was actually inserted (not a duplicate)
                        cursor = conn.execute(
                            "SELECT changes()"
                        )
                        changes = cursor.fetchone()[0]
                        if changes > 0:
                            accepted += 1
                        else:
                            duplicates += 1
                    else:
                        duplicates += 1

                except Exception as e:
                    errors += 1
                    error_details.append({
                        "event_id": event.get("event_id", "unknown"),
                        "error": str(e)
                    })

        # Recount properly: total - errors = attempted inserts
        # We need to handle the INSERT OR IGNORE dedup counting correctly
        logger.info(
            f"Ingested batch: accepted={accepted}, duplicates={duplicates}, errors={errors}"
        )
        return accepted, duplicates, errors, error_details

    def ingest_events_batch(self, events: List[Dict[str, Any]]) -> Tuple[int, int, int, List[Dict]]:
        """
        Optimized batch ingest with proper duplicate counting.
        Uses INSERT OR IGNORE for idempotency.
        """
        accepted = 0
        duplicates = 0
        errors = 0
        error_details = []

        with self.get_db() as conn:
            for event in events:
                try:
                    metadata = event.get("metadata") or {}

                    # Check if event already exists
                    existing = conn.execute(
                        "SELECT 1 FROM events WHERE event_id = ?",
                        (event["event_id"],)
                    ).fetchone()

                    if existing:
                        duplicates += 1
                        continue

                    conn.execute(
                        """
                        INSERT INTO events 
                        (event_id, store_id, camera_id, visitor_id, event_type, 
                         timestamp, zone_id, dwell_ms, is_staff, confidence,
                         queue_depth, sku_zone, session_seq)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            event["event_id"],
                            event["store_id"],
                            event["camera_id"],
                            event["visitor_id"],
                            event["event_type"],
                            event["timestamp"],
                            event.get("zone_id"),
                            event.get("dwell_ms", 0),
                            1 if event.get("is_staff", False) else 0,
                            event.get("confidence", 0.0),
                            metadata.get("queue_depth"),
                            metadata.get("sku_zone"),
                            metadata.get("session_seq"),
                        )
                    )
                    accepted += 1

                except sqlite3.IntegrityError:
                    duplicates += 1
                except Exception as e:
                    errors += 1
                    error_details.append({
                        "event_id": event.get("event_id", "unknown"),
                        "error": str(e)
                    })

        logger.info(
            f"Batch ingest: accepted={accepted}, duplicates={duplicates}, errors={errors}"
        )
        return accepted, duplicates, errors, error_details

    # ============================================
    # Metrics Queries
    # ============================================

    def get_latest_event_date(self, store_id: str) -> Optional[str]:
        """Get the date of the most recent event for a store."""
        with self.get_db() as conn:
            row = conn.execute(
                """
                SELECT MAX(substr(timestamp, 1, 10)) as latest_date
                FROM events
                WHERE store_id = ?
                """,
                (store_id,)
            ).fetchone()
            return row["latest_date"] if row and row["latest_date"] else None


    def get_unique_visitors(self, store_id: str, date: Optional[str] = None) -> int:
        """Count unique non-staff visitors for a given date."""
        date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self.get_db() as conn:
            row = conn.execute(
                """
                SELECT COUNT(DISTINCT visitor_id) as count
                FROM events
                WHERE store_id = ? 
                  AND is_staff = 0 
                  AND event_type = 'ENTRY'
                  AND timestamp LIKE ?
                """,
                (store_id, f"{date}%")
            ).fetchone()
            return row["count"] if row else 0

    def get_total_entries(self, store_id: str, date: Optional[str] = None) -> int:
        """Count total entry events for a given date."""
        date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self.get_db() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) as count
                FROM events
                WHERE store_id = ? 
                  AND is_staff = 0 
                  AND event_type = 'ENTRY'
                  AND timestamp LIKE ?
                """,
                (store_id, f"{date}%")
            ).fetchone()
            return row["count"] if row else 0

    def get_conversion_data(self, store_id: str, date: Optional[str] = None) -> Tuple[int, int]:
        """
        Compute conversion: visitors in billing zone within 5-min window 
        before a POS transaction.
        
        Returns: (converted_visitors, total_visitors)
        """
        date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self.get_db() as conn:
            # Total unique non-staff visitors
            total_row = conn.execute(
                """
                SELECT COUNT(DISTINCT visitor_id) as total
                FROM events
                WHERE store_id = ? AND is_staff = 0 AND event_type = 'ENTRY'
                  AND timestamp LIKE ?
                """,
                (store_id, f"{date}%")
            ).fetchone()
            total_visitors = total_row["total"] if total_row else 0

            if total_visitors == 0:
                return 0, 0

            # Find visitors who were in billing zone within 5 minutes before a POS transaction
            converted_row = conn.execute(
                """
                SELECT COUNT(DISTINCT e.visitor_id) as converted
                FROM events e
                INNER JOIN pos_transactions p ON e.store_id = p.store_id
                WHERE e.store_id = ?
                  AND e.is_staff = 0
                  AND e.event_type IN ('ZONE_ENTER', 'ZONE_DWELL', 'BILLING_QUEUE_JOIN')
                  AND e.zone_id IN ('BILLING', 'CHECKOUT', 'BILLING_COUNTER')
                  AND e.timestamp LIKE ?
                  AND datetime(e.timestamp) >= datetime(p.timestamp, '-5 minutes')
                  AND datetime(e.timestamp) <= datetime(p.timestamp)
                """,
                (store_id, f"{date}%")
            ).fetchone()
            converted = converted_row["converted"] if converted_row else 0

            return converted, total_visitors

    def get_avg_dwell_per_zone(self, store_id: str, date: Optional[str] = None) -> List[Dict]:
        """Average dwell time per zone for non-staff visitors."""
        date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self.get_db() as conn:
            rows = conn.execute(
                """
                SELECT zone_id, 
                       AVG(dwell_ms) as avg_dwell_ms,
                       COUNT(*) as visit_count
                FROM events
                WHERE store_id = ? 
                  AND is_staff = 0 
                  AND event_type = 'ZONE_DWELL'
                  AND zone_id IS NOT NULL
                  AND timestamp LIKE ?
                GROUP BY zone_id
                ORDER BY avg_dwell_ms DESC
                """,
                (store_id, f"{date}%")
            ).fetchall()
            return [dict(row) for row in rows]

    def get_queue_depth(self, store_id: str) -> int:
        """Get the most recent queue depth."""
        with self.get_db() as conn:
            row = conn.execute(
                """
                SELECT queue_depth
                FROM events
                WHERE store_id = ? 
                  AND event_type = 'BILLING_QUEUE_JOIN'
                  AND queue_depth IS NOT NULL
                ORDER BY timestamp DESC
                LIMIT 1
                """,
                (store_id,)
            ).fetchone()
            return row["queue_depth"] if row else 0

    def get_abandonment_data(self, store_id: str, date: Optional[str] = None) -> Tuple[int, int]:
        """
        Compute abandonment rate from BILLING_QUEUE events.
        
        Returns: (abandoned_count, total_queue_joins)
        """
        date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self.get_db() as conn:
            abandoned = conn.execute(
                """
                SELECT COUNT(*) as count FROM events
                WHERE store_id = ? AND event_type = 'BILLING_QUEUE_ABANDON'
                  AND timestamp LIKE ?
                """,
                (store_id, f"{date}%")
            ).fetchone()["count"]

            total_joins = conn.execute(
                """
                SELECT COUNT(*) as count FROM events
                WHERE store_id = ? AND event_type = 'BILLING_QUEUE_JOIN'
                  AND timestamp LIKE ?
                """,
                (store_id, f"{date}%")
            ).fetchone()["count"]

            return abandoned, total_joins

    def get_avg_basket_value(self, store_id: str, date: Optional[str] = None) -> float:
        """Average basket value from POS transactions."""
        date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self.get_db() as conn:
            row = conn.execute(
                """
                SELECT AVG(basket_value_inr) as avg_value
                FROM pos_transactions
                WHERE store_id = ? AND timestamp LIKE ?
                """,
                (store_id, f"{date}%")
            ).fetchone()
            return round(row["avg_value"], 2) if row and row["avg_value"] else 0.0

    # ============================================
    # Funnel Queries
    # ============================================

    def get_funnel_data(self, store_id: str, date: Optional[str] = None) -> Dict[str, int]:
        """
        Get visitor counts at each funnel stage.
        Session-based: no double-counting re-entries.
        """
        date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self.get_db() as conn:
            # Stage 1: Entry — unique visitors who entered
            entry_count = conn.execute(
                """
                SELECT COUNT(DISTINCT visitor_id) as count
                FROM events
                WHERE store_id = ? AND is_staff = 0
                  AND event_type = 'ENTRY' AND timestamp LIKE ?
                """,
                (store_id, f"{date}%")
            ).fetchone()["count"]

            # Stage 2: Zone Visit — unique visitors with at least one ZONE_ENTER
            # Note: visitor_ids are per-camera, so we count independently
            zone_visit_count = conn.execute(
                """
                SELECT COUNT(DISTINCT visitor_id) as count
                FROM events
                WHERE store_id = ? AND is_staff = 0
                  AND event_type = 'ZONE_ENTER' AND timestamp LIKE ?
                """,
                (store_id, f"{date}%")
            ).fetchone()["count"]

            # Stage 3: Billing Queue — unique visitors who joined billing queue
            billing_count = conn.execute(
                """
                SELECT COUNT(DISTINCT visitor_id) as count
                FROM events
                WHERE store_id = ? AND is_staff = 0
                  AND event_type = 'BILLING_QUEUE_JOIN' AND timestamp LIKE ?
                """,
                (store_id, f"{date}%")
            ).fetchone()["count"]

            # Stage 4: Purchase — visitors correlated with POS transaction
            # (visitors in billing zone within 5-min window before transaction)
            purchase_count, _ = self.get_conversion_data(store_id, date)

            return {
                "entry": entry_count,
                "zone_visit": zone_visit_count,
                "billing_queue": billing_count,
                "purchase": purchase_count
            }

    # ============================================
    # Heatmap Queries
    # ============================================

    def get_heatmap_data(self, store_id: str, date: Optional[str] = None) -> List[Dict]:
        """
        Zone heatmap: visit frequency + avg dwell, normalized 0-100.
        """
        date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self.get_db() as conn:
            rows = conn.execute(
                """
                SELECT 
                    zone_id,
                    COUNT(DISTINCT visitor_id) as unique_visitors,
                    COUNT(*) as visit_count,
                    AVG(CASE WHEN event_type = 'ZONE_DWELL' THEN dwell_ms ELSE NULL END) as avg_dwell_ms
                FROM events
                WHERE store_id = ? 
                  AND is_staff = 0
                  AND zone_id IS NOT NULL
                  AND event_type IN ('ZONE_ENTER', 'ZONE_DWELL')
                  AND timestamp LIKE ?
                GROUP BY zone_id
                """,
                (store_id, f"{date}%")
            ).fetchall()

            results = [dict(row) for row in rows]

            # Normalize visit counts to 0-100 scale
            if results:
                max_visits = max(r["visit_count"] for r in results) or 1
                for r in results:
                    r["normalized_score"] = round((r["visit_count"] / max_visits) * 100, 1)
                    r["avg_dwell_ms"] = round(r["avg_dwell_ms"] or 0, 1)
                    r["low_confidence"] = r["unique_visitors"] < 20

            return results

    # ============================================
    # Anomaly Detection Queries
    # ============================================

    def get_anomaly_data(self, store_id: str) -> Dict[str, Any]:
        """Gather data needed for anomaly detection."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self.get_db() as conn:
            # Current queue depth
            queue_depth = self.get_queue_depth(store_id)

            # Average queue depth (historical)
            avg_queue = conn.execute(
                """
                SELECT AVG(queue_depth) as avg_depth
                FROM events
                WHERE store_id = ? AND event_type = 'BILLING_QUEUE_JOIN'
                  AND queue_depth IS NOT NULL
                """,
                (store_id,)
            ).fetchone()
            avg_queue_depth = avg_queue["avg_depth"] if avg_queue and avg_queue["avg_depth"] else 0

            # Today's conversion rate
            converted, total = self.get_conversion_data(store_id, today)
            today_conversion = converted / total if total > 0 else 0

            # Historical conversion rate (all data)
            hist_converted = conn.execute(
                """
                SELECT COUNT(DISTINCT e.visitor_id) as converted
                FROM events e
                INNER JOIN pos_transactions p ON e.store_id = p.store_id
                WHERE e.store_id = ?
                  AND e.is_staff = 0
                  AND e.event_type IN ('ZONE_ENTER', 'ZONE_DWELL', 'BILLING_QUEUE_JOIN')
                  AND e.zone_id IN ('BILLING', 'CHECKOUT', 'BILLING_COUNTER')
                  AND datetime(e.timestamp) >= datetime(p.timestamp, '-5 minutes')
                  AND datetime(e.timestamp) <= datetime(p.timestamp)
                """,
                (store_id,)
            ).fetchone()["converted"]

            hist_total = conn.execute(
                """
                SELECT COUNT(DISTINCT visitor_id) as total
                FROM events
                WHERE store_id = ? AND is_staff = 0 AND event_type = 'ENTRY'
                """,
                (store_id,)
            ).fetchone()["total"]

            hist_conversion = hist_converted / hist_total if hist_total > 0 else 0

            # Dead zones — zones with no activity in last 30 minutes
            dead_zones = conn.execute(
                """
                SELECT DISTINCT zone_id FROM events
                WHERE store_id = ? AND zone_id IS NOT NULL
                EXCEPT
                SELECT DISTINCT zone_id FROM events
                WHERE store_id = ? AND zone_id IS NOT NULL
                  AND datetime(timestamp) >= datetime('now', '-30 minutes')
                """,
                (store_id, store_id)
            ).fetchall()

            return {
                "queue_depth": queue_depth,
                "avg_queue_depth": avg_queue_depth,
                "today_conversion": today_conversion,
                "hist_conversion": hist_conversion,
                "dead_zones": [row["zone_id"] for row in dead_zones],
            }

    # ============================================
    # Health Queries
    # ============================================

    def get_health_data(self) -> Dict[str, Any]:
        """Get service health data."""
        with self.get_db() as conn:
            # Total event count
            total = conn.execute("SELECT COUNT(*) as count FROM events").fetchone()["count"]

            # Per-store status
            stores = conn.execute(
                """
                SELECT store_id, 
                       MAX(timestamp) as last_event_at,
                       COUNT(*) as event_count
                FROM events
                GROUP BY store_id
                """
            ).fetchall()

            return {
                "total_events": total,
                "stores": [dict(s) for s in stores],
                "uptime_seconds": self.uptime_seconds,
            }

    # ============================================
    # Data Loading
    # ============================================

    def load_pos_transactions(self, csv_path: str = POS_DATA_PATH) -> int:
        """Load POS transactions from CSV file."""
        if not os.path.exists(csv_path):
            logger.warning(f"POS data file not found: {csv_path}")
            return 0

        count = 0
        with self.get_db() as conn:
            with open(csv_path, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    try:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO pos_transactions 
                            (store_id, transaction_id, timestamp, basket_value_inr)
                            VALUES (?, ?, ?, ?)
                            """,
                            (
                                row.get("store_id", "").strip(),
                                row.get("transaction_id", "").strip(),
                                row.get("timestamp", "").strip(),
                                float(row.get("basket_value_inr", row.get("amount", 0))),
                            )
                        )
                        count += 1
                    except (ValueError, KeyError) as e:
                        logger.warning(f"Skipping invalid POS row: {e}")

        logger.info(f"Loaded {count} POS transactions from {csv_path}")
        return count

    def load_store_layouts(self, json_path: str = STORE_LAYOUT_PATH) -> int:
        """Load store layout/zone definitions from JSON file."""
        if not os.path.exists(json_path):
            logger.warning(f"Store layout file not found: {json_path}")
            return 0

        count = 0
        with open(json_path, "r", encoding="utf-8") as f:
            layouts = json.load(f)

        with self.get_db() as conn:
            # Handle both dict-of-stores and list-of-stores formats
            if isinstance(layouts, dict):
                for store_id, layout in layouts.items():
                    conn.execute(
                        "INSERT OR REPLACE INTO store_layouts (store_id, layout_json) VALUES (?, ?)",
                        (store_id, json.dumps(layout))
                    )
                    count += 1
            elif isinstance(layouts, list):
                for layout in layouts:
                    store_id = layout.get("store_id", layout.get("id", ""))
                    conn.execute(
                        "INSERT OR REPLACE INTO store_layouts (store_id, layout_json) VALUES (?, ?)",
                        (store_id, json.dumps(layout))
                    )
                    count += 1

        logger.info(f"Loaded {count} store layouts from {json_path}")
        return count

    def get_store_layout(self, store_id: str) -> Optional[Dict]:
        """Get zone definitions for a specific store."""
        with self.get_db() as conn:
            row = conn.execute(
                "SELECT layout_json FROM store_layouts WHERE store_id = ?",
                (store_id,)
            ).fetchone()
            if row:
                return json.loads(row["layout_json"])
            return None

    def get_all_store_ids(self) -> List[str]:
        """Get all known store IDs."""
        with self.get_db() as conn:
            # Combine store IDs from events and layouts
            rows = conn.execute(
                """
                SELECT DISTINCT store_id FROM (
                    SELECT store_id FROM events
                    UNION
                    SELECT store_id FROM store_layouts
                    UNION
                    SELECT store_id FROM pos_transactions
                )
                ORDER BY store_id
                """
            ).fetchall()
            return [row["store_id"] for row in rows]


# ============================================
# Global Database Instance
# ============================================

_db: Optional[DatabaseManager] = None


def get_database() -> DatabaseManager:
    """Get the global database instance."""
    global _db
    if _db is None:
        _db = DatabaseManager()
    return _db


def initialize_database() -> DatabaseManager:
    """Initialize the database and load reference data."""
    global _db
    _db = DatabaseManager()
    _db.load_pos_transactions()
    _db.load_store_layouts()
    return _db
