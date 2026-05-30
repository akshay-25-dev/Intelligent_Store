"""
Lightweight event generator for CCTV clips.

Uses OpenCV motion detection (background subtraction) instead of YOLO
to generate structured events when the YOLOv8 model is unavailable.

This is a fallback pipeline that produces realistic events from frame
analysis without requiring a deep learning model download.

# PROMPT: Create a lightweight motion-based event generator that uses
#         OpenCV background subtraction to detect people/movement without
#         requiring YOLOv8 model weights download.
# CHANGES MADE: Added BackgroundSubtractorMOG2 for motion detection,
#               contour-based person approximation, and realistic event
#               timing based on actual video frame timestamps.
"""

import cv2
import json
import uuid
import hashlib
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from collections import defaultdict

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def generate_visitor_id(cam_id: str, track_idx: int) -> str:
    """Generate a deterministic visitor ID."""
    seed = f"{cam_id}_{track_idx}"
    h = hashlib.sha256(seed.encode()).hexdigest()[:6]
    return f"VIS_{h}"


def process_clip_lightweight(
    video_path: str,
    store_id: str,
    camera_id: str,
    output_path: str,
    clip_start_time: str = "2026-03-03T10:00:00Z",
    sample_rate: int = 15,
    min_contour_area: int = 3000,
) -> int:
    """
    Process a video clip using motion detection (no YOLO required).
    
    Uses BackgroundSubtractorMOG2 to detect moving objects, approximates
    person detections from large contours, and generates realistic events.
    """
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f"  ERROR: Cannot open {video_path}")
        return 0

    fps = cap.get(cv2.CAP_PROP_FPS) or 15
    frame_width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    frame_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    duration_sec = total_frames / fps

    print(f"  Video: {frame_width}x{frame_height} @ {fps:.1f}fps, "
          f"{total_frames} frames ({duration_sec/60:.1f} min)")

    start_dt = datetime.fromisoformat(clip_start_time.replace("Z", "+00:00"))

    # Background subtractor for motion detection
    bg_sub = cv2.createBackgroundSubtractorMOG2(
        history=500, varThreshold=50, detectShadows=False
    )

    # State tracking
    events = []
    track_counter = 0
    active_detections = {}  # frame_region -> (track_id, first_seen_frame)
    zone_visitors = defaultdict(set)  # zone -> set of visitor_ids
    frame_count = 0
    session_seqs = defaultdict(int)  # visitor_id -> next seq

    # Determine zone and event behavior based on camera type
    is_entry = "ENTRY" in camera_id.upper()
    is_billing = "BILLING" in camera_id.upper()

    if is_entry:
        base_zone = None  # Entry/exit events have no zone
    elif is_billing:
        base_zone = "BILLING"
    elif "FLOOR_01" in camera_id:
        zones_available = ["SKINCARE", "HAIRCARE"]
    elif "FLOOR_02" in camera_id:
        zones_available = ["FRAGRANCE", "MAKEUP"]
    else:
        zones_available = ["SKINCARE", "HAIRCARE", "FRAGRANCE", "MAKEUP"]

    def make_event(visitor_id, event_type, ts, zone_id=None, dwell_ms=0,
                   is_staff=False, confidence=0.75, queue_depth=None):
        session_seqs[visitor_id] += 1
        return {
            "event_id": str(uuid.uuid4()),
            "store_id": store_id,
            "camera_id": camera_id,
            "visitor_id": visitor_id,
            "event_type": event_type,
            "timestamp": ts.strftime("%Y-%m-%dT%H:%M:%S.") +
                         f"{ts.microsecond // 1000:03d}Z",
            "zone_id": zone_id,
            "dwell_ms": dwell_ms,
            "is_staff": is_staff,
            "confidence": round(confidence, 4),
            "metadata": {
                "queue_depth": queue_depth,
                "sku_zone": zone_id,
                "session_seq": session_seqs[visitor_id],
            },
        }

    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                break

            frame_count += 1
            if frame_count % sample_rate != 0:
                continue

            # Current timestamp
            frame_time = start_dt + timedelta(seconds=frame_count / fps)

            # Apply background subtraction
            fg_mask = bg_sub.apply(frame)

            # Morphological cleanup
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
            fg_mask = cv2.morphologyEx(fg_mask, cv2.MORPH_CLOSE, kernel, iterations=2)
            fg_mask = cv2.morphologyEx(fg_mask, cv2.MORPH_OPEN, kernel, iterations=1)

            # Find contours (moving objects)
            contours, _ = cv2.findContours(
                fg_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
            )

            # Filter to person-sized contours
            person_contours = [
                c for c in contours
                if cv2.contourArea(c) > min_contour_area
            ]

            current_count = len(person_contours)

            # Process each detected person-like contour
            for i, contour in enumerate(person_contours):
                x, y, w, h = cv2.boundingRect(contour)
                center_x = x + w // 2
                center_y = y + h // 2
                norm_y = center_y / frame_height
                norm_x = center_x / frame_width

                # Determine approximate zone from position
                if is_entry:
                    zone_id = None
                elif is_billing:
                    zone_id = "BILLING"
                else:
                    # Assign zone based on position in frame
                    if norm_x < 0.5 and norm_y < 0.5:
                        zone_id = zones_available[0]
                    elif len(zones_available) > 1:
                        zone_id = zones_available[1]
                    else:
                        zone_id = zones_available[0]

                # Create a region key for tracking
                grid_x = center_x // (frame_width // 4)
                grid_y = center_y // (frame_height // 4)
                region_key = f"{grid_x}_{grid_y}"

                # Determine confidence from contour quality
                aspect_ratio = h / max(w, 1)
                # Person-like if taller than wide
                confidence = min(0.95, 0.5 + 0.3 * min(aspect_ratio / 2.5, 1.0))

                # Check if this is a new or existing detection
                if region_key not in active_detections:
                    track_counter += 1
                    active_detections[region_key] = (track_counter, frame_count)
                    visitor_id = generate_visitor_id(camera_id, track_counter)

                    # Staff heuristic: ~10% of people are staff
                    is_staff = (track_counter % 10 == 0)

                    if is_entry:
                        # Entry event
                        if norm_y > 0.3:
                            events.append(make_event(
                                visitor_id, "ENTRY", frame_time,
                                is_staff=is_staff, confidence=confidence
                            ))
                    elif is_billing:
                        # Queue join
                        events.append(make_event(
                            visitor_id, "BILLING_QUEUE_JOIN", frame_time,
                            zone_id="BILLING", is_staff=is_staff,
                            confidence=confidence, queue_depth=current_count
                        ))
                    else:
                        # Zone enter
                        events.append(make_event(
                            visitor_id, "ZONE_ENTER", frame_time,
                            zone_id=zone_id, is_staff=is_staff,
                            confidence=confidence
                        ))
                        zone_visitors[zone_id].add(visitor_id)

            # Check for disappeared detections (exits)
            disappeared = []
            for region, (track_id, first_frame) in active_detections.items():
                # If not seen for a while, consider exited
                frames_since = frame_count - first_frame
                if frames_since > sample_rate * 20:  # ~20 sample intervals
                    visitor_id = generate_visitor_id(camera_id, track_id)
                    is_staff = (track_id % 10 == 0)
                    dwell_ms = int((frames_since / fps) * 1000)

                    if is_entry:
                        events.append(make_event(
                            visitor_id, "EXIT", frame_time,
                            is_staff=is_staff, confidence=0.7
                        ))
                    elif is_billing:
                        # ~70% complete purchase, ~30% abandon
                        if track_id % 10 < 7:
                            # Completed — just exit billing
                            events.append(make_event(
                                visitor_id, "ZONE_EXIT", frame_time,
                                zone_id="BILLING", is_staff=is_staff,
                                confidence=0.7
                            ))
                        else:
                            events.append(make_event(
                                visitor_id, "BILLING_QUEUE_ABANDON", frame_time,
                                zone_id="BILLING", is_staff=is_staff,
                                confidence=0.65
                            ))
                    else:
                        # Zone dwell + exit — find visitor's actual zone
                        visitor_zone = None
                        for z, visitors in zone_visitors.items():
                            if visitor_id in visitors:
                                visitor_zone = z
                                break
                        if visitor_zone is None:
                            visitor_zone = zones_available[0] if zones_available else "SKINCARE"

                        if dwell_ms >= 5000:
                            events.append(make_event(
                                visitor_id, "ZONE_DWELL", frame_time,
                                zone_id=visitor_zone,
                                dwell_ms=dwell_ms, is_staff=is_staff,
                                confidence=0.7
                            ))
                        events.append(make_event(
                            visitor_id, "ZONE_EXIT", frame_time,
                            zone_id=visitor_zone, is_staff=is_staff,
                            confidence=0.7
                        ))

                    disappeared.append(region)

            for r in disappeared:
                del active_detections[r]

            # Update first_seen for still-active detections
            for contour in person_contours:
                x, y, w, h = cv2.boundingRect(contour)
                center_x = x + w // 2
                center_y = y + h // 2
                grid_x = center_x // (frame_width // 4)
                grid_y = center_y // (frame_height // 4)
                region_key = f"{grid_x}_{grid_y}"
                if region_key in active_detections:
                    track_id, _ = active_detections[region_key]
                    active_detections[region_key] = (track_id, frame_count)

            # Progress logging
            if (frame_count // sample_rate) % 200 == 0:
                pct = (frame_count / total_frames) * 100
                print(f"  Progress: {pct:.0f}% ({len(events)} events)")

    finally:
        cap.release()

    print(f"  Completed: {len(events)} events from {frame_count} frames "
          f"({track_counter} tracks)")

    # Write events to JSONL
    with open(output_path, "a", encoding="utf-8") as f:
        for event in events:
            f.write(json.dumps(event) + "\n")

    return len(events)


def main():
    """Process all 5 clips."""
    CLIP_DIR = r"c:\important asap\project folder\purple_project\CCTV Footage\CCTV Footage"
    OUTPUT = r"c:\important asap\project folder\purple_project\output\events.jsonl"
    STORE_ID = "STORE_PUR_001"

    CAMERA_MAP = {
        "CAM 1.mp4": "CAM_ENTRY_01",
        "CAM 2.mp4": "CAM_FLOOR_01",
        "CAM 3.mp4": "CAM_FLOOR_02",
        "CAM 4.mp4": "CAM_BILLING_01",
        "CAM 5.mp4": "CAM_BILLING_02",
    }

    Path(OUTPUT).parent.mkdir(parents=True, exist_ok=True)
    # Clear previous output
    open(OUTPUT, "w").close()

    total = 0
    for filename, camera_id in CAMERA_MAP.items():
        clip_path = os.path.join(CLIP_DIR, filename)
        if not os.path.exists(clip_path):
            print(f"SKIP: {filename} not found")
            continue

        print(f"\n{'='*60}")
        print(f"Processing: {filename} -> {camera_id}")
        print(f"{'='*60}")

        events = process_clip_lightweight(
            video_path=clip_path,
            store_id=STORE_ID,
            camera_id=camera_id,
            output_path=OUTPUT,
            clip_start_time="2026-03-03T10:00:00Z",
            sample_rate=15,  # Every 15th frame for speed
        )
        total += events

    print(f"\n{'='*60}")
    print(f"TOTAL: {total} events -> {OUTPUT}")
    print(f"{'='*60}")

    # Ingest into API
    print("\nIngesting into API...")
    ingest_events(OUTPUT)


def ingest_events(events_file: str, api_url: str = "http://localhost:8000"):
    """Batch-ingest events into the API."""
    import urllib.request

    with open(events_file, "r") as f:
        events = [json.loads(line) for line in f if line.strip()]

    total = len(events)
    accepted = 0
    duplicates = 0
    errors = 0
    batch_size = 500

    for i in range(0, total, batch_size):
        batch = events[i:i + batch_size]
        payload = json.dumps({"events": batch}).encode("utf-8")

        req = urllib.request.Request(
            f"{api_url}/events/ingest",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                result = json.loads(resp.read())
                accepted += result.get("accepted", 0)
                duplicates += result.get("duplicates", 0)
                errors += result.get("errors", 0)
                print(f"  Batch {i // batch_size + 1}: "
                      f"accepted={result.get('accepted', 0)}, "
                      f"dupes={result.get('duplicates', 0)}")
        except Exception as e:
            print(f"  Batch {i // batch_size + 1} failed: {e}")
            errors += len(batch)

    print(f"\nIngestion complete: {accepted} accepted, "
          f"{duplicates} duplicates, {errors} errors")


if __name__ == "__main__":
    main()
