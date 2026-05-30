#!/bin/bash
# ============================================
# Store Intelligence — Detection Pipeline Runner
# ============================================
# Processes all CCTV clips and ingests events into the API.
#
# Usage:
#   chmod +x pipeline/run.sh
#   ./pipeline/run.sh [--data-dir ./data] [--api-url http://localhost:8000]
#
# Prerequisites:
#   - Python 3.10+ with dependencies installed
#   - CCTV clips in data/clips/ directory
#   - store_layout.json in data/ directory
#   - API running (docker compose up)
# ============================================

set -euo pipefail

# Configuration
DATA_DIR="${1:-./data}"
API_URL="${2:-http://localhost:8000}"
OUTPUT_DIR="./output"
MODEL="yolov8n.pt"
SAMPLE_RATE=3

echo "============================================"
echo "Store Intelligence — Detection Pipeline"
echo "============================================"
echo "Data directory: $DATA_DIR"
echo "API URL:        $API_URL"
echo "Output:         $OUTPUT_DIR"
echo "Model:          $MODEL"
echo "Sample rate:    every ${SAMPLE_RATE} frames"
echo "============================================"

# Create output directory
mkdir -p "$OUTPUT_DIR"

# Clear previous output
> "$OUTPUT_DIR/events.jsonl"

# ---- Process all clips ----
CLIP_DIR="$DATA_DIR/clips"

if [ ! -d "$CLIP_DIR" ]; then
    echo "ERROR: Clips directory not found: $CLIP_DIR"
    echo "Please place CCTV clips in $CLIP_DIR"
    exit 1
fi

TOTAL_EVENTS=0

# Iterate over store directories
for store_dir in "$CLIP_DIR"/*/; do
    if [ ! -d "$store_dir" ]; then
        continue
    fi

    STORE_ID=$(basename "$store_dir")
    echo ""
    echo "---- Processing store: $STORE_ID ----"

    # Process each camera clip
    for clip in "$store_dir"*.mp4 "$store_dir"*.avi "$store_dir"*.mkv; do
        if [ ! -f "$clip" ]; then
            continue
        fi

        FILENAME=$(basename "$clip")
        
        # Determine camera ID from filename
        if echo "$FILENAME" | grep -qi "entry"; then
            CAMERA_ID="CAM_ENTRY_01"
        elif echo "$FILENAME" | grep -qi "billing\|checkout"; then
            CAMERA_ID="CAM_BILLING_01"
        elif echo "$FILENAME" | grep -qi "floor\|main"; then
            CAMERA_ID="CAM_FLOOR_01"
        else
            CAMERA_ID="CAM_UNKNOWN_01"
        fi

        echo "  Processing: $FILENAME (camera: $CAMERA_ID)"

        python -m pipeline.detect \
            --video "$clip" \
            --store-id "$STORE_ID" \
            --camera-id "$CAMERA_ID" \
            --output "$OUTPUT_DIR/events.jsonl" \
            --layout "$DATA_DIR/store_layout.json" \
            --model "$MODEL" \
            --sample-rate "$SAMPLE_RATE"
    done
done

# ---- Count total events ----
if [ -f "$OUTPUT_DIR/events.jsonl" ]; then
    TOTAL_EVENTS=$(wc -l < "$OUTPUT_DIR/events.jsonl")
fi

echo ""
echo "============================================"
echo "Detection complete: $TOTAL_EVENTS events generated"
echo "Output: $OUTPUT_DIR/events.jsonl"
echo "============================================"

# ---- Ingest events into API ----
echo ""
echo "Ingesting events into API..."

if [ "$TOTAL_EVENTS" -gt 0 ]; then
    # Split into batches of 500 and POST to API
    python -c "
import json
import sys
import urllib.request

events_file = '$OUTPUT_DIR/events.jsonl'
api_url = '$API_URL/events/ingest'
batch_size = 500

events = []
with open(events_file, 'r') as f:
    for line in f:
        line = line.strip()
        if line:
            events.append(json.loads(line))

total = len(events)
accepted = 0
duplicates = 0
errors = 0

for i in range(0, total, batch_size):
    batch = events[i:i + batch_size]
    payload = json.dumps({'events': batch}).encode('utf-8')
    
    req = urllib.request.Request(
        api_url,
        data=payload,
        headers={'Content-Type': 'application/json'},
        method='POST',
    )
    
    try:
        with urllib.request.urlopen(req) as resp:
            result = json.loads(resp.read())
            accepted += result.get('accepted', 0)
            duplicates += result.get('duplicates', 0)
            errors += result.get('errors', 0)
            print(f'  Batch {i // batch_size + 1}: {result}')
    except Exception as e:
        print(f'  Batch {i // batch_size + 1} failed: {e}', file=sys.stderr)
        errors += len(batch)

print(f'')
print(f'Ingestion complete: {accepted} accepted, {duplicates} duplicates, {errors} errors')
"
else
    echo "No events to ingest."
fi

echo ""
echo "============================================"
echo "Pipeline complete! Check your dashboard:"
echo "  ${API_URL}/dashboard"
echo "  ${API_URL}/docs"
echo "============================================"
