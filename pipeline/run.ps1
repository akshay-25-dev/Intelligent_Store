# ============================================
# Store Intelligence — Detection Pipeline Runner (Windows)
# ============================================
# Usage:
#   .\pipeline\run.ps1 [-DataDir .\data] [-ApiUrl http://localhost:8000]
# ============================================

param(
    [string]$DataDir = ".\data",
    [string]$ApiUrl = "http://localhost:8000",
    [string]$Model = "yolov8n.pt",
    [int]$SampleRate = 3
)

$OutputDir = ".\output"
$ErrorActionPreference = "Stop"

Write-Host "============================================" -ForegroundColor Cyan
Write-Host "Store Intelligence — Detection Pipeline" -ForegroundColor Cyan
Write-Host "============================================" -ForegroundColor Cyan
Write-Host "Data directory: $DataDir"
Write-Host "API URL:        $ApiUrl"
Write-Host "Output:         $OutputDir"
Write-Host "Model:          $Model"
Write-Host "Sample rate:    every $SampleRate frames"
Write-Host "============================================" -ForegroundColor Cyan

# Create output directory
New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null

# Clear previous output
"" | Set-Content "$OutputDir\events.jsonl" -NoNewline

$ClipDir = Join-Path $DataDir "clips"

if (-not (Test-Path $ClipDir)) {
    Write-Host "ERROR: Clips directory not found: $ClipDir" -ForegroundColor Red
    Write-Host "Please place CCTV clips in $ClipDir"
    exit 1
}

# Process all store directories
$storeDirs = Get-ChildItem -Path $ClipDir -Directory

foreach ($storeDir in $storeDirs) {
    $StoreId = $storeDir.Name
    Write-Host ""
    Write-Host "---- Processing store: $StoreId ----" -ForegroundColor Yellow

    $clips = Get-ChildItem -Path $storeDir.FullName -File -Include @("*.mp4", "*.avi", "*.mkv") -Recurse

    foreach ($clip in $clips) {
        $filename = $clip.Name.ToLower()

        # Determine camera ID
        if ($filename -match "entry") {
            $CameraId = "CAM_ENTRY_01"
        } elseif ($filename -match "billing|checkout") {
            $CameraId = "CAM_BILLING_01"
        } elseif ($filename -match "floor|main") {
            $CameraId = "CAM_FLOOR_01"
        } else {
            $CameraId = "CAM_UNKNOWN_01"
        }

        Write-Host "  Processing: $($clip.Name) (camera: $CameraId)"

        python -m pipeline.detect `
            --video $clip.FullName `
            --store-id $StoreId `
            --camera-id $CameraId `
            --output "$OutputDir\events.jsonl" `
            --layout "$DataDir\store_layout.json" `
            --model $Model `
            --sample-rate $SampleRate
    }
}

# Count events
$totalEvents = 0
if (Test-Path "$OutputDir\events.jsonl") {
    $totalEvents = (Get-Content "$OutputDir\events.jsonl" | Where-Object { $_.Trim() -ne "" } | Measure-Object).Count
}

Write-Host ""
Write-Host "============================================" -ForegroundColor Green
Write-Host "Detection complete: $totalEvents events generated" -ForegroundColor Green
Write-Host "============================================" -ForegroundColor Green

# Ingest into API
if ($totalEvents -gt 0) {
    Write-Host ""
    Write-Host "Ingesting events into API..."

    python -c @"
import json, urllib.request, sys

with open('$($OutputDir -replace '\\','/')/events.jsonl', 'r') as f:
    events = [json.loads(l) for l in f if l.strip()]

total, accepted, dupes, errs = len(events), 0, 0, 0
for i in range(0, total, 500):
    batch = events[i:i+500]
    payload = json.dumps({'events': batch}).encode()
    req = urllib.request.Request('$ApiUrl/events/ingest', data=payload, headers={'Content-Type': 'application/json'}, method='POST')
    try:
        with urllib.request.urlopen(req) as resp:
            r = json.loads(resp.read())
            accepted += r.get('accepted', 0)
            dupes += r.get('duplicates', 0)
            errs += r.get('errors', 0)
            print(f'  Batch {i//500+1}: {r}')
    except Exception as e:
        print(f'  Batch {i//500+1} failed: {e}', file=sys.stderr)
        errs += len(batch)

print(f'\nIngestion complete: {accepted} accepted, {dupes} duplicates, {errs} errors')
"@
}

Write-Host ""
Write-Host "Pipeline complete! Check your dashboard:" -ForegroundColor Green
Write-Host "  $ApiUrl/dashboard"
Write-Host "  $ApiUrl/docs"
