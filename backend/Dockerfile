# One image for the API, the worker and one-off CLI commands (migrate, seed, eval).
# Build context is the repository root so the eval corpus and fixtures can be copied in:
#   docker build -f backend/Dockerfile -t documind-api .
FROM python:3.11-slim-bookworm AS base

ARG WITH_OCR=false
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Optional Tesseract for image-only pages. Off by default: without it scanned pages are flagged, not read.
RUN if [ "$WITH_OCR" = "true" ]; then \
      apt-get update && apt-get install -y --no-install-recommends tesseract-ocr && rm -rf /var/lib/apt/lists/*; \
    fi

WORKDIR /app/backend
COPY backend/requirements.txt backend/requirements.lock ./
RUN pip install -r requirements.txt -c requirements.lock

COPY backend/ ./
COPY eval/ /app/eval/
COPY fixtures/ /app/fixtures/

RUN useradd --create-home --uid 10001 documind && mkdir -p /app/var && chown -R documind /app/var /app/eval/results
USER documind

EXPOSE 8010
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8010/api/healthz',timeout=2).status==200 else 1)"

# --timeout-graceful-shutdown lets in-flight requests finish on SIGTERM.
CMD ["uvicorn", "app.api.main:app", "--host", "0.0.0.0", "--port", "8010", "--timeout-graceful-shutdown", "20"]
