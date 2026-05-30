# Architecture & Design — Store Intelligence System

## System Overview

The Store Intelligence System transforms raw CCTV footage from retail stores into actionable business analytics. It operates as a four-stage pipeline:

1. **Detection Layer** — Processes video frames to detect, track, and classify people
2. **Event Stream** — Converts raw detections into structured behavioral events
3. **Intelligence API** — Ingests events, computes metrics, and serves queryable endpoints
4. **Live Dashboard** — Visualizes metrics in real-time via a web interface

The entire system is containerized and starts with a single `docker compose up` command.

## Architecture Diagram

```
┌──────────────────────────────────────────────────────────────────────┐
│                        DETECTION PIPELINE                            │
│                                                                      │
│   ┌─────────┐    ┌──────────┐    ┌──────────┐    ┌──────────────┐   │
│   │  CCTV   │───▶│ YOLOv8n  │───▶│ByteTrack │───▶│ Zone + Staff │   │
│   │ Frames  │    │ (Person) │    │(Tracking)│    │Classification│   │
│   └─────────┘    └──────────┘    └──────────┘    └──────┬───────┘   │
│                                                          │           │
│                                               ┌──────────▼─────┐    │
│                                               │  EventEmitter  │    │
│                                               │ (events.jsonl) │    │
│                                               └───────┬────────┘    │
└───────────────────────────────────────────────────────┼─────────────┘
                                                        │
                                              POST /events/ingest
                                                        │
┌───────────────────────────────────────────────────────▼──────────────┐
│                        INTELLIGENCE API (FastAPI)                     │
│                                                                      │
│   ┌────────────┐   ┌──────────┐   ┌────────────┐   ┌────────────┐  │
│   │ Ingestion  │   │ Metrics  │   │   Funnel   │   │  Heatmap   │  │
│   │ (dedup +   │   │(visitors,│   │(4-stage    │   │(normalized │  │
│   │  validate) │   │ conv %)  │   │ drop-off)  │   │  0-100)    │  │
│   └─────┬──────┘   └────┬─────┘   └─────┬──────┘   └─────┬──────┘  │
│         │                │               │                │          │
│         ▼                ▼               ▼                ▼          │
│   ┌──────────────────────────────────────────────────────────────┐   │
│   │                   SQLite (WAL mode)                          │   │
│   │   events │ pos_transactions │ store_layouts                  │   │
│   └──────────────────────────────────────────────────────────────┘   │
│                                                                      │
│   ┌────────────┐   ┌──────────┐   ┌─────────────────────────────┐   │
│   │ Anomalies  │   │  Health  │   │   Structured Logging        │   │
│   │(spike,drop,│   │(stale    │   │   (trace_id, latency_ms)    │   │
│   │ dead zone) │   │ feed)    │   │                             │   │
│   └────────────┘   └──────────┘   └─────────────────────────────┘   │
└──────────────────────────────────┬───────────────────────────────────┘
                                   │
                              /dashboard
                                   │
┌──────────────────────────────────▼───────────────────────────────────┐
│                        LIVE DASHBOARD                                │
│   Metrics Cards │ Funnel Chart │ Zone Heatmap │ Anomaly Alerts      │
│   (auto-refresh every 5 seconds via HTTP polling)                    │
└──────────────────────────────────────────────────────────────────────┘
```

## Data Flow

### Event Lifecycle

1. A CCTV frame is processed by YOLOv8 → person bounding boxes
2. ByteTrack assigns persistent track IDs across frames
3. Track positions are mapped to zones from `store_layout.json`
4. Behavioral events are constructed (ENTRY, EXIT, ZONE_DWELL, etc.)
5. Events are written to `events.jsonl` in the required schema
6. `run.sh` batch-ingests events via `POST /events/ingest`
7. API deduplicates by `event_id` and stores in SQLite
8. Metrics are computed in real-time from the events table

### Conversion Rate Calculation

The North Star Metric — Offline Store Conversion Rate — is computed as:

```
Conversion Rate = Visitors in billing zone within 5 min of POS transaction
                  ─────────────────────────────────────────────────────────
                  Total unique non-staff visitors (ENTRY events)
```

This correlation is done by **time window + store** because there is no customer ID in the POS data.

## AI-Assisted Decisions

### 1. Detection Model Selection
I used Claude (Anthropic) to evaluate trade-offs between YOLOv8 variants, RT-DETR, and MediaPipe for person detection. The AI helped compare inference speed vs accuracy for different model sizes on CPU vs GPU. I ultimately chose **YOLOv8n** based on the recommendation that for 1080p/15fps CCTV with simple person detection (single class), the nano model provides sufficient accuracy while maintaining processable frame rates on CPU hardware. The AI also suggested using confidence thresholds of 0.25 (intentionally low per the spec requirement to not suppress low-confidence events).

### 2. Database Architecture
I considered PostgreSQL (more production-standard) vs SQLite (simpler deployment). The AI suggested that for this challenge's scale — thousands of events across 5 stores — SQLite with WAL mode provides sufficient concurrency for the single-API-instance use case, while eliminating the need for a second Docker service. This simplifies the `docker compose up` experience and reduces the chance of acceptance gate failures from database connection issues.

### 3. Event Schema Design
The AI helped design the metadata structure to support both required fields (queue_depth, sku_zone, session_seq) and future extensibility. It suggested using `session_seq` as an ordinal counter per visitor to enable session reconstruction without timestamp sorting, and keeping zone_id as null for ENTRY/EXIT events (rather than "ENTRANCE") to match the specification exactly.

## Edge Case Handling

| Edge Case | Approach |
|-----------|----------|
| **Group entry** | ByteTrack assigns separate track IDs per individual |
| **Staff detection** | Heuristic: flagged if person visits 70%+ of all zones |
| **Re-entry** | Same visitor_id reused; REENTRY event emitted |
| **Partial occlusion** | Low confidence score preserved (not suppressed) |
| **Queue buildup** | queue_depth tracked via person count in billing zone |
| **Empty store** | All endpoints return zeroes, not null or errors |
| **Camera overlap** | Visitor IDs scoped per camera; cross-camera dedup via API |
| **Zero purchases** | Conversion rate = 0.0, not error or null |

## Production Readiness

- **Containerized**: `docker compose up` starts everything. No manual steps.
- **Structured logging**: Every request logged with trace_id, store_id, endpoint, latency_ms
- **Idempotent ingestion**: POST same batch twice → no duplicates
- **Graceful degradation**: HTTP 503 with structured body, no raw stack traces
- **Health monitoring**: STALE_FEED warnings, per-store status, database connectivity
- **Test coverage**: 30+ tests covering happy path, edge cases, and schema compliance
