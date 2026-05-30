"""
Main detection + tracking script for CCTV footage processing.

Uses YOLOv8 for person detection and ByteTrack (via supervision) for
multi-object tracking. Processes each video clip frame-by-frame and
produces structured events.

Architecture:
    Video Frame → YOLOv8 (detect persons) → ByteTrack (assign IDs) 
    → Zone Classification → Event Emission → events.jsonl

# PROMPT: Build the main detection pipeline using YOLOv8 and ByteTrack/supervision
#         to process CCTV clips and produce structured behavioral events.
# CHANGES MADE: Added configurable frame sampling rate for CPU/GPU flexibility,
#               proper cleanup on interruption, and progress logging.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
)
logger = logging.getLogger("store_intelligence.pipeline.detect")


def load_model(model_name: str = "yolov8n.pt"):
    """
    Load YOLOv8 model for person detection.
    
    Model choice: YOLOv8n (nano) — optimized for speed on CPU.
    Trade-off: slightly lower accuracy vs YOLOv8s/m, but 3-5x faster.
    Documented in CHOICES.md.
    """
    try:
        from ultralytics import YOLO
        model = YOLO(model_name)
        logger.info(f"Loaded detection model: {model_name}")
        return model
    except ImportError:
        logger.error("ultralytics not installed. Run: pip install ultralytics")
        sys.exit(1)


def create_tracker():
    """
    Create ByteTrack tracker via supervision library.
    
    ByteTrack chosen over DeepSORT because:
    - No separate Re-ID model needed (simpler pipeline)
    - Better performance on crowded scenes
    - Lower compute requirements
    Documented in CHOICES.md.
    """
    try:
        import supervision as sv
        tracker = sv.ByteTrack(
            track_activation_threshold=0.25,
            lost_track_buffer=30,
            minimum_matching_threshold=0.8,
            frame_rate=15,
        )
        logger.info("ByteTrack tracker initialized")
        return tracker
    except ImportError:
        logger.error("supervision not installed. Run: pip install supervision")
        sys.exit(1)


def load_store_layout(layout_path: str, store_id: str) -> Dict:
    """Load zone definitions for a specific store from store_layout.json."""
    if not os.path.exists(layout_path):
        logger.warning(f"Store layout file not found: {layout_path}")
        return {}

    with open(layout_path, "r") as f:
        layouts = json.load(f)

    # Handle different possible JSON structures
    if isinstance(layouts, dict):
        return layouts.get(store_id, {})
    elif isinstance(layouts, list):
        for layout in layouts:
            if layout.get("store_id") == store_id or layout.get("id") == store_id:
                return layout
    return {}


def classify_zone(
    center_x: float,
    center_y: float,
    frame_width: int,
    frame_height: int,
    camera_id: str,
    zones: Dict,
) -> Optional[str]:
    """
    Classify which zone a person is in based on their bounding box center.
    
    Uses zone polygons from store_layout.json if available,
    otherwise falls back to heuristic zone assignment based on camera type.
    """
    # Normalize coordinates to 0-1 range
    norm_x = center_x / frame_width
    norm_y = center_y / frame_height

    # Check if zones have polygon definitions
    zone_defs = zones.get("zones", zones.get("zone_definitions", []))
    if isinstance(zone_defs, list):
        for zone_def in zone_defs:
            polygon = zone_def.get("polygon", zone_def.get("coordinates", []))
            if polygon and _point_in_polygon(norm_x, norm_y, polygon):
                return zone_def.get("zone_id", zone_def.get("name", "UNKNOWN"))

    # Fallback: heuristic zone assignment based on camera type
    if "ENTRY" in camera_id.upper():
        return "ENTRANCE"
    elif "BILLING" in camera_id.upper() or "CHECKOUT" in camera_id.upper():
        return "BILLING"
    else:
        # Floor camera — divide into zones by position
        if norm_y < 0.33:
            return "SKINCARE"
        elif norm_y < 0.66:
            return "HAIRCARE"
        else:
            return "FRAGRANCE"


def _point_in_polygon(x: float, y: float, polygon: List) -> bool:
    """Ray-casting point-in-polygon test."""
    n = len(polygon)
    inside = False
    j = n - 1
    for i in range(n):
        # Handle both [x,y] pairs and {"x": ..., "y": ...} dicts
        if isinstance(polygon[i], dict):
            xi, yi = polygon[i]["x"], polygon[i]["y"]
            xj, yj = polygon[j]["x"], polygon[j]["y"]
        else:
            xi, yi = polygon[i][0], polygon[i][1]
            xj, yj = polygon[j][0], polygon[j][1]

        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi + 1e-10) + xi):
            inside = not inside
        j = i
    return inside


def detect_staff(
    track_history: Dict[int, List],
    track_id: int,
    zone_transitions: Dict[int, set],
    total_zones: int = 4,
) -> bool:
    """
    Classify whether a tracked person is store staff.
    
    Heuristic: Staff members visit significantly more zones and move
    through the store more frequently than customers.
    
    Criteria:
    - Visits 70%+ of all zones → likely staff
    - Has been tracked for a long time with constant movement → likely staff
    """
    visited_zones = zone_transitions.get(track_id, set())
    if total_zones > 0 and len(visited_zones) / total_zones >= 0.7:
        return True

    # Check movement pattern — staff move constantly
    history = track_history.get(track_id, [])
    if len(history) > 100:  # Seen in many frames
        # Calculate movement variance
        if len(history) >= 10:
            positions = np.array(history[-20:])
            variance = np.var(positions, axis=0).sum()
            if variance > 10000:  # High movement variance
                return True

    return False


def process_video(
    video_path: str,
    store_id: str,
    camera_id: str,
    output_path: str,
    layout_path: str = "data/store_layout.json",
    model_name: str = "yolov8n.pt",
    sample_rate: int = 3,
    clip_start_time: Optional[str] = None,
) -> int:
    """
    Process a single video clip and emit structured events.
    
    Args:
        video_path: Path to the CCTV video clip
        store_id: Store identifier (e.g., STORE_BLR_002)
        camera_id: Camera identifier (e.g., CAM_ENTRY_01)
        output_path: Path to output JSONL file
        layout_path: Path to store_layout.json
        model_name: YOLOv8 model variant
        sample_rate: Process every Nth frame (higher = faster, lower accuracy)
        clip_start_time: ISO-8601 start time of the clip
    
    Returns:
        Number of events emitted
    """
    import cv2
    import supervision as sv
    from pipeline.emit import EventEmitter

    # Load model and create tracker
    model = load_model(model_name)
    tracker = create_tracker()

    # Load store layout
    zones = load_store_layout(layout_path, store_id)

    # Parse clip start time
    if clip_start_time:
        try:
            start_dt = datetime.fromisoformat(clip_start_time.replace("Z", "+00:00"))
        except ValueError:
            start_dt = datetime.now(timezone.utc)
    else:
        start_dt = datetime.now(timezone.utc)

    # Open video
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        logger.error(f"Cannot open video: {video_path}")
        return 0

    fps = cap.get(cv2.CAP_PROP_FPS) or 15
    frame_width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    frame_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))

    logger.info(
        f"Processing {video_path}: {total_frames} frames @ {fps}fps "
        f"({frame_width}x{frame_height}), sampling every {sample_rate} frames"
    )

    # Initialize event emitter
    emitter = EventEmitter(
        store_id=store_id,
        camera_id=camera_id,
        output_path=output_path,
        start_time=start_dt,
        fps=fps,
    )

    # Tracking state
    track_history: Dict[int, List] = {}
    zone_transitions: Dict[int, set] = {}
    active_tracks: Dict[int, str] = {}  # track_id -> current zone
    dwell_timers: Dict[int, Dict[str, float]] = {}  # track_id -> {zone: start_time}
    entered_visitors: set = set()  # Track IDs that have entered
    exited_visitors: set = set()   # Track IDs that have exited

    frame_count = 0
    event_count = 0

    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                break

            frame_count += 1

            # Skip frames for speed
            if frame_count % sample_rate != 0:
                continue

            # Calculate timestamp for this frame
            frame_time_offset = frame_count / fps
            frame_timestamp = start_dt + timedelta(seconds=frame_time_offset)

            # ---- Detection ----
            results = model(frame, classes=[0], conf=0.25, verbose=False)  # class 0 = person

            if len(results) == 0 or results[0].boxes is None:
                continue

            # Convert to supervision Detections
            detections = sv.Detections.from_ultralytics(results[0])

            if len(detections) == 0:
                continue

            # ---- Tracking ----
            tracked = tracker.update_with_detections(detections)

            for i in range(len(tracked)):
                track_id = int(tracked.tracker_id[i]) if tracked.tracker_id is not None else i
                bbox = tracked.xyxy[i]
                confidence = float(tracked.confidence[i]) if tracked.confidence is not None else 0.5

                # Calculate center point
                center_x = (bbox[0] + bbox[2]) / 2
                center_y = (bbox[1] + bbox[3]) / 2

                # Store track history
                if track_id not in track_history:
                    track_history[track_id] = []
                track_history[track_id].append([center_x, center_y])

                # ---- Zone Classification ----
                current_zone = classify_zone(
                    center_x, center_y, frame_width, frame_height, camera_id, zones
                )

                # Track zone transitions
                if track_id not in zone_transitions:
                    zone_transitions[track_id] = set()
                if current_zone:
                    zone_transitions[track_id].add(current_zone)

                # ---- Staff Detection ----
                is_staff = detect_staff(track_history, track_id, zone_transitions)

                # ---- Entry/Exit Detection ----
                # Heuristic: use vertical position relative to camera
                if "ENTRY" in camera_id.upper():
                    norm_y = center_y / frame_height

                    # Entry: person appears at top and moves down
                    if track_id not in entered_visitors and norm_y > 0.3:
                        history = track_history[track_id]
                        if len(history) >= 3:
                            # Check if moving inward (top to bottom for entry cam)
                            y_start = history[0][1]
                            if y_start < center_y:  # Moving down = entering
                                entered_visitors.add(track_id)
                                events = emitter.emit_entry(
                                    track_id, confidence, is_staff, frame_timestamp
                                )
                                event_count += events

                    # Exit: person moves toward exit (bottom to top)
                    elif track_id in entered_visitors and track_id not in exited_visitors:
                        if norm_y < 0.2:
                            history = track_history[track_id]
                            if len(history) >= 3:
                                y_recent = history[-1][1]
                                y_prev = history[-3][1]
                                if y_recent < y_prev:  # Moving up = exiting
                                    exited_visitors.add(track_id)
                                    events = emitter.emit_exit(
                                        track_id, confidence, is_staff, frame_timestamp
                                    )
                                    event_count += events

                # ---- Zone Enter/Exit Events ----
                prev_zone = active_tracks.get(track_id)
                if current_zone != prev_zone:
                    if prev_zone is not None:
                        # Left previous zone
                        events = emitter.emit_zone_exit(
                            track_id, prev_zone, confidence, is_staff, frame_timestamp
                        )
                        event_count += events

                        # Check and emit dwell event for time spent in previous zone
                        if track_id in dwell_timers and prev_zone in dwell_timers[track_id]:
                            dwell_start = dwell_timers[track_id][prev_zone]
                            dwell_ms = int((frame_timestamp - dwell_start).total_seconds() * 1000)
                            if dwell_ms >= 30000:  # Only emit if 30+ seconds
                                events = emitter.emit_zone_dwell(
                                    track_id, prev_zone, dwell_ms,
                                    confidence, is_staff, frame_timestamp
                                )
                                event_count += events
                            del dwell_timers[track_id][prev_zone]

                    if current_zone is not None:
                        # Entered new zone
                        events = emitter.emit_zone_enter(
                            track_id, current_zone, confidence, is_staff, frame_timestamp
                        )
                        event_count += events

                        # Start dwell timer
                        if track_id not in dwell_timers:
                            dwell_timers[track_id] = {}
                        dwell_timers[track_id][current_zone] = frame_timestamp

                    active_tracks[track_id] = current_zone

                # ---- Periodic Dwell Events (every 30s) ----
                elif current_zone and track_id in dwell_timers:
                    if current_zone in dwell_timers[track_id]:
                        dwell_start = dwell_timers[track_id][current_zone]
                        elapsed_ms = int((frame_timestamp - dwell_start).total_seconds() * 1000)
                        # Emit every 30 seconds of continuous dwell
                        if elapsed_ms >= 30000 and elapsed_ms % 30000 < (sample_rate / fps * 1000 + 100):
                            events = emitter.emit_zone_dwell(
                                track_id, current_zone, elapsed_ms,
                                confidence, is_staff, frame_timestamp
                            )
                            event_count += events

            # Progress logging every 500 processed frames
            if (frame_count // sample_rate) % 500 == 0:
                progress = (frame_count / total_frames) * 100
                logger.info(
                    f"Progress: {progress:.1f}% ({frame_count}/{total_frames} frames, "
                    f"{event_count} events emitted)"
                )

    finally:
        cap.release()
        emitter.close()

    logger.info(
        f"Completed {video_path}: {event_count} events from "
        f"{frame_count} frames ({len(entered_visitors)} entries, "
        f"{len(exited_visitors)} exits)"
    )

    return event_count


def main():
    """CLI entry point for the detection pipeline."""
    parser = argparse.ArgumentParser(
        description="Store Intelligence Detection Pipeline — Process CCTV clips"
    )
    parser.add_argument(
        "--video", "-v", required=True,
        help="Path to video clip or directory of clips"
    )
    parser.add_argument(
        "--store-id", "-s", required=True,
        help="Store identifier (e.g., STORE_BLR_002)"
    )
    parser.add_argument(
        "--camera-id", "-c", required=True,
        help="Camera identifier (e.g., CAM_ENTRY_01)"
    )
    parser.add_argument(
        "--output", "-o", default="output/events.jsonl",
        help="Output JSONL file path (default: output/events.jsonl)"
    )
    parser.add_argument(
        "--layout", "-l", default="data/store_layout.json",
        help="Path to store_layout.json"
    )
    parser.add_argument(
        "--model", "-m", default="yolov8n.pt",
        help="YOLOv8 model variant (default: yolov8n.pt)"
    )
    parser.add_argument(
        "--sample-rate", "-r", type=int, default=3,
        help="Process every Nth frame (default: 3)"
    )
    parser.add_argument(
        "--start-time", "-t",
        help="Clip start time in ISO-8601 format"
    )

    args = parser.parse_args()

    # Create output directory
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)

    # Process video(s)
    if os.path.isdir(args.video):
        # Process all video files in directory
        video_extensions = {".mp4", ".avi", ".mkv", ".mov"}
        total_events = 0
        for video_file in sorted(Path(args.video).iterdir()):
            if video_file.suffix.lower() in video_extensions:
                events = process_video(
                    str(video_file),
                    args.store_id,
                    args.camera_id,
                    args.output,
                    args.layout,
                    args.model,
                    args.sample_rate,
                    args.start_time,
                )
                total_events += events
        logger.info(f"Total events from directory: {total_events}")
    else:
        events = process_video(
            args.video,
            args.store_id,
            args.camera_id,
            args.output,
            args.layout,
            args.model,
            args.sample_rate,
            args.start_time,
        )
        logger.info(f"Total events: {events}")


if __name__ == "__main__":
    main()
