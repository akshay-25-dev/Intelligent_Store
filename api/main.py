"""
Store Intelligence API — Main Application

FastAPI application that serves as the core of the Store Intelligence System.
Ingests detection pipeline events, computes real-time analytics, detects anomalies,
and serves a live dashboard.

Architecture:
    Raw CCTV → Detection Pipeline → events.jsonl → POST /events/ingest → SQLite
    SQLite → GET /stores/{id}/metrics|funnel|heatmap|anomalies → Dashboard

# PROMPT: Create the main FastAPI application that wires together all endpoint
#         modules, serves static dashboard files, and handles startup/shutdown.
# CHANGES MADE: Added structured error handling (no stack traces in responses),
#               CORS for dashboard, and graceful startup with data loading.
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from api.database import initialize_database
from api.middleware import StructuredLoggingMiddleware, setup_logging

# Import route modules
from api.ingestion import router as ingestion_router
from api.metrics import router as metrics_router
from api.funnel import router as funnel_router
from api.heatmap import router as heatmap_router
from api.anomalies import router as anomalies_router
from api.health import router as health_router

logger = logging.getLogger("store_intelligence.main")


# ============================================
# Application Lifespan (startup/shutdown)
# ============================================

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application startup and shutdown logic.
    
    Startup: Initialize database, load POS data, load store layouts.
    Shutdown: Clean up resources.
    """
    # ---- Startup ----
    log_level = os.environ.get("LOG_LEVEL", "INFO")
    setup_logging(log_level)
    logger.info("=" * 60)
    logger.info("Store Intelligence API — Starting up")
    logger.info("=" * 60)

    try:
        db = initialize_database()
        logger.info(
            f"Database ready. "
            f"Loaded reference data from environment paths."
        )
    except Exception as e:
        logger.error(f"Database initialization failed: {e}")
        # Don't crash — API should start even without data files
        # This allows docker compose up to succeed for acceptance gate
        from api.database import DatabaseManager
        db = DatabaseManager()
        logger.warning("Started with empty database (no reference data loaded)")

    logger.info("Store Intelligence API — Ready to serve requests")
    logger.info("=" * 60)

    yield

    # ---- Shutdown ----
    logger.info("Store Intelligence API — Shutting down")


# ============================================
# FastAPI Application
# ============================================

app = FastAPI(
    title="Store Intelligence API",
    description=(
        "AI-powered retail store intelligence system. "
        "Ingests detection pipeline events from CCTV footage and provides "
        "real-time analytics, conversion funnel analysis, zone heatmaps, "
        "and anomaly detection."
    ),
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)


# ============================================
# Middleware
# ============================================

# CORS — allow dashboard and external clients
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Structured logging
app.add_middleware(StructuredLoggingMiddleware)


# ============================================
# Exception Handlers (no stack traces in responses)
# ============================================

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """
    Catch all unhandled exceptions.
    Return structured error body — never expose raw stack traces.
    """
    logger.error(
        f"Unhandled exception on {request.method} {request.url.path}: {exc}",
        exc_info=True,
    )
    return JSONResponse(
        status_code=503,
        content={
            "error": "service_unavailable",
            "message": "An internal error occurred. Please try again later.",
            "path": request.url.path,
        },
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    """Handle HTTP exceptions with structured responses."""
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": "http_error",
            "message": exc.detail,
            "status_code": exc.status_code,
            "path": request.url.path,
        },
    )


# ============================================
# Route Registration
# ============================================

app.include_router(ingestion_router)
app.include_router(metrics_router)
app.include_router(funnel_router)
app.include_router(heatmap_router)
app.include_router(anomalies_router)
app.include_router(health_router)


# ============================================
# Dashboard Static Files
# ============================================

# Serve the dashboard at /dashboard
dashboard_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "dashboard")
if os.path.exists(dashboard_path):
    app.mount("/dashboard", StaticFiles(directory=dashboard_path, html=True), name="dashboard")
    logger.info(f"Dashboard mounted at /dashboard from {dashboard_path}")


# ============================================
# Root Endpoint
# ============================================

@app.get("/", tags=["root"])
async def root():
    """API root — provides links to documentation and endpoints."""
    return {
        "service": "Store Intelligence API",
        "version": "1.0.0",
        "documentation": "/docs",
        "endpoints": {
            "ingest": "POST /events/ingest",
            "metrics": "GET /stores/{store_id}/metrics",
            "funnel": "GET /stores/{store_id}/funnel",
            "heatmap": "GET /stores/{store_id}/heatmap",
            "anomalies": "GET /stores/{store_id}/anomalies",
            "health": "GET /health",
            "dashboard": "/dashboard",
        },
    }
