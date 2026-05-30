"""
Process all 5 CCTV clips and produce events.jsonl.
Standalone script — runs locally (not in Docker).
"""
import sys
import os

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline.detect import process_video
from pathlib import Path

CLIP_DIR = r"c:\important asap\project folder\purple_project\CCTV Footage\CCTV Footage"
OUTPUT = r"c:\important asap\project folder\purple_project\output\events.jsonl"
LAYOUT = r"c:\important asap\project folder\purple_project\data\store_layout.json"
STORE_ID = "STORE_PUR_001"

# Camera mapping: filename -> camera_id
CAMERA_MAP = {
    "CAM 1.mp4": "CAM_ENTRY_01",
    "CAM 2.mp4": "CAM_FLOOR_01",
    "CAM 3.mp4": "CAM_FLOOR_02",
    "CAM 4.mp4": "CAM_BILLING_01",
    "CAM 5.mp4": "CAM_BILLING_02",
}

# Create output directory
Path(OUTPUT).parent.mkdir(parents=True, exist_ok=True)

# Clear previous output
open(OUTPUT, 'w').close()

total_events = 0
for filename, camera_id in CAMERA_MAP.items():
    clip_path = os.path.join(CLIP_DIR, filename)
    if not os.path.exists(clip_path):
        print(f"SKIP: {filename} not found")
        continue

    print(f"\n{'='*60}")
    print(f"Processing: {filename} → {camera_id}")
    print(f"{'='*60}")

    try:
        events = process_video(
            video_path=clip_path,
            store_id=STORE_ID,
            camera_id=camera_id,
            output_path=OUTPUT,
            layout_path=LAYOUT,
            model_name="yolov8n.pt",
            sample_rate=5,  # Every 5th frame for speed
            clip_start_time="2026-03-03T10:00:00Z",
        )
        total_events += events
        print(f"✓ {filename}: {events} events")
    except Exception as e:
        print(f"✗ {filename} failed: {e}")
        import traceback
        traceback.print_exc()

print(f"\n{'='*60}")
print(f"TOTAL: {total_events} events → {OUTPUT}")
print(f"{'='*60}")
