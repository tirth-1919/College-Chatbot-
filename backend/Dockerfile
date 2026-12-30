# Multi-stage hardened production Dockerfile for FastAPI Backend & Workers
FROM python:3.11-slim AS builder

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt

# Final production stage
FROM python:3.11-slim AS runner

WORKDIR /app

# Install minimal runtime dependencies (curl for healthchecks, tesseract for OCR engine)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    libpq5 \
    tesseract-ocr \
    tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

# Create unprivileged application user
RUN groupadd -g 10001 appgroup && \
    useradd -u 10001 -g appgroup -s /bin/bash -m appuser

# Copy installed Python packages from builder
COPY --from=builder /root/.local /home/appuser/.local

ENV PATH="/home/appuser/.local/bin:$PATH"
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV SERVICE_HEALTH_PATH=/api/v1/health
ENV PYTHONPATH=/home/appuser/.local/lib/python3.11/site-packages
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

# Playwright's Python package does not include browser binaries. Install the
# matching Linux libraries and Chromium headless shell into the shared runtime
# image used by both the API and crawler worker.
RUN python -m playwright install-deps chromium \
    && python -m playwright install chromium --only-shell \
    && chmod -R a+rX /ms-playwright

# Render's health probes reach the worker through the container network.
ENV WORKER_HTTP_HOST=0.0.0.0

# Copy source code with appropriate permissions
COPY --chown=appuser:appgroup . /app

RUN mkdir -p /app/celerybeat && chown appuser:appgroup /app/celerybeat

USER appuser

EXPOSE 8000

# Container liveness check (API container serves HTTP on 8000; Celery worker
# containers override this via compose, since they serve no HTTP port)
HEALTHCHECK --interval=20s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -f "http://localhost:${PORT:-8000}${SERVICE_HEALTH_PATH}" || exit 1

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers ${WEB_CONCURRENCY:-1} --proxy-headers --forwarded-allow-ips '*'"]
