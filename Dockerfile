FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FASTEMBED_CACHE_PATH=/app/model_cache

WORKDIR /app

COPY requirements.txt .
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        postgresql-client \
        ca-certificates \
        tzdata \
        libgomp1 \
        libglib2.0-0 \
        libsm6 \
        libxext6 \
        libxrender1 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt \
    && useradd --system --uid 10001 --create-home appuser

# Pre-cache CLIP ViT-B/32 Vision + Text & ResNet50 ONNX models inside the image
COPY warmup_models.py ./
RUN mkdir -p /app/model_cache \
    && python warmup_models.py || true

COPY server.py visual_engine.py internet_search.py schema.sql backup.py restore_archive.py reset_admin_password.py manifest.json sw.js apple-touch-icon.png favicon.ico ./
COPY templates ./templates
COPY static ./static

RUN mkdir -p /app/uploads /backups /app/secrets \
    && chown -R appuser:appuser /app /backups

USER appuser
EXPOSE 8000

CMD ["gunicorn", "--worker-class", "gthread", "--workers", "2", "--threads", "16", "--timeout", "600", "--bind", "0.0.0.0:8000", "--access-logfile", "-", "server:app"]
