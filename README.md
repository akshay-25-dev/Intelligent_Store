# Store Intelligence System

An AI-powered retail store intelligence system that processes raw CCTV footage to provide real-time analytics, conversion funnels, zone heatmaps, and anomaly detection via a production-ready REST API.

Built for the Purplle Tech Challenge 2026 — Round 2.

## Quick Start (5 Commands)

```bash
# 1. Clone the repository
git clone https://github.com/akshay-25-dev/Intelligent_Store.git && cd Intelligent_Store

# 2. Place your dataset
# Copy the CCTV clips, store_layout.json, pos_transactions.csv,
# sample_events.jsonl, and assertions.py into the data/ directory.

# 3. Start the API
docker compose up -d

# 4. Verify it's running
curl http://localhost:8000/health

# 5. Run the detection pipeline (optional — processes CCTV clips)
# On Linux/Mac:
chmod +x pipeline/run.sh && ./pipeline/run.sh
# On Windows:
powershell -ExecutionPolicy Bypass -File pipeline\run.ps1
```

## Architecture

```
Raw CCTV Clips → Detection Pipeline (YOLOv8 + ByteTrack) → events.jsonl
                                                                ↓
                                                    POST /events/ingest
                                                                ↓
pos_transactions.csv → ┐                              SQLite Database
store_layout.json   → ┘                                        ↓
                                                    Intelligence API (FastAPI)
                                                                ↓
                                            ┌───────────────────┼───────────────────┐
                                        /metrics          /funnel            /dashboard
                                        /heatmap         /anomalies          /health
```

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/events/ingest` | POST | Ingest batches of up to 500 detection events |
| `/stores/{id}/metrics` | GET | Real-time store metrics (visitors, conversion, dwell, queue) |
| `/stores/{id}/funnel` | GET | Conversion funnel: Entry → Zone → Billing → Purchase |
| `/stores/{id}/heatmap` | GET | Zone visit frequency + dwell, normalized 0-100 |
| `/stores/{id}/anomalies` | GET | Active anomalies: queue spikes, conversion drops, dead zones |
| `/health` | GET | Service health, per-store feed status, STALE_FEED warnings |
| `/docs` | GET | Interactive API documentation (Swagger UI) |
| `/dashboard` | GET | Live web dashboard with real-time metrics |

## Project Structure

```
store-intelligence/
├── api/                        # FastAPI application
│   ├── main.py                 # App entry point, middleware, routing
│   ├── models.py               # Pydantic v2 models (event schema, responses)
│   ├── database.py             # SQLite layer with WAL mode
│   ├── ingestion.py            # POST /events/ingest endpoint
│   ├── metrics.py              # GET /stores/{id}/metrics endpoint
│   ├── funnel.py               # GET /stores/{id}/funnel endpoint
│   ├── heatmap.py              # GET /stores/{id}/heatmap endpoint
│   ├── anomalies.py            # GET /stores/{id}/anomalies endpoint
│   ├── health.py               # GET /health endpoint
│   └── middleware.py           # Structured logging middleware
├── pipeline/                   # Detection pipeline
│   ├── detect.py               # YOLOv8 + ByteTrack detection + tracking
│   ├── emit.py                 # Event schema construction + JSONL output
│   ├── run.sh                  # One-command pipeline runner (Linux/Mac)
│   └── run.ps1                 # One-command pipeline runner (Windows)
├── dashboard/                  # Live web dashboard
│   ├── index.html              # Dashboard UI
│   ├── style.css               # Dark theme with glassmorphism
│   └── app.js                  # Real-time data fetching + rendering
├── tests/                      # Test suite
│   ├── test_api.py             # Integration tests (all endpoints)
│   ├── test_pipeline.py        # Schema compliance tests
│   ├── test_metrics.py         # Metrics computation tests
│   └── test_anomalies.py       # Anomaly detection tests
├── docs/
│   ├── DESIGN.md               # Architecture + AI-assisted decisions
│   └── CHOICES.md              # Key decisions with full reasoning
├── data/                       # Dataset (not committed to git)
│   ├── clips/                  # CCTV video clips
│   ├── store_layout.json       # Zone definitions
│   ├── pos_transactions.csv    # POS transaction data
│   └── sample_events.jsonl     # Sample events for validation
├── docker-compose.yml          # Docker Compose configuration
├── Dockerfile                  # Container build definition
├── requirements.txt            # Python dependencies
└── README.md                   # This file
```

## Running the Detection Pipeline

The detection pipeline processes CCTV clips and produces structured events:

```bash
# Process a single clip
python -m pipeline.detect \
    --video data/clips/STORE_BLR_002/entry_cam.mp4 \
    --store-id STORE_BLR_002 \
    --camera-id CAM_ENTRY_01 \
    --output output/events.jsonl

# Process all clips at once
./pipeline/run.sh

# The run script automatically:
# 1. Processes all clips in data/clips/
# 2. Generates events.jsonl
# 3. Ingests events into the API via POST /events/ingest
```

## Running Tests

```bash
# Install test dependencies
pip install -r requirements.txt

# Run all tests with coverage
pytest tests/ -v --cov=api --cov-report=term-missing

# Run specific test files
pytest tests/test_api.py -v        # Integration tests
pytest tests/test_pipeline.py -v   # Schema tests
pytest tests/test_metrics.py -v    # Metrics tests
pytest tests/test_anomalies.py -v  # Anomaly tests
```

## Configuration

Environment variables (set in docker-compose.yml):

| Variable | Default | Description |
|----------|---------|-------------|
| `DATABASE_PATH` | `data/store_intelligence.db` | SQLite database file path |
| `POS_DATA_PATH` | `data/pos_transactions.csv` | POS transaction data |
| `STORE_LAYOUT_PATH` | `data/store_layout.json` | Store zone definitions |
| `LOG_LEVEL` | `INFO` | Logging level |
| `STALE_THRESHOLD_MINUTES` | `10` | STALE_FEED warning threshold |

## Technology Stack

- **API**: Python 3.12, FastAPI, Pydantic v2, Uvicorn
- **Database**: SQLite with WAL mode
- **Detection**: YOLOv8 (Ultralytics), ByteTrack (Supervision)
- **Containerization**: Docker, Docker Compose
- **Dashboard**: Vanilla HTML/CSS/JS with real-time polling
- **Testing**: pytest, httpx, pytest-cov

## Live Dashboard (Part E)

The live dashboard is available at **http://localhost:8000/dashboard/** after starting the API.

Features:
- Real-time metrics cards (visitors, conversion, queue depth, abandonment, basket value)
- Animated conversion funnel (Entry → Zone Visit → Billing → Purchase)
- Zone heatmap with color-coded intensity scores (0-100)
- Active anomaly alerts with severity levels and suggested actions
- Zone dwell time comparison bars
- Auto-refresh every 5 seconds
- Store selector dropdown
