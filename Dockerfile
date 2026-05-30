# ============================================
# Store Intelligence System — API Container
# Lightweight build: only API dependencies, no ML
# Detection pipeline runs on host machine
# ============================================

FROM python:3.12-slim

# Prevent Python from buffering stdout/stderr
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Install API-only dependencies (fast — no torch/cuda)
COPY api/requirements.txt ./requirements-api.txt
RUN pip install --no-cache-dir -r requirements-api.txt

# Copy application code
COPY api/ ./api/
COPY pipeline/ ./pipeline/
COPY dashboard/ ./dashboard/
COPY tests/ ./tests/

# Create data and output directories
RUN mkdir -p /app/data /app/output

# Expose API port
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" || exit 1

# Run the API server
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--log-level", "info"]
