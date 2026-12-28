FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Install system ffmpeg and nodejs (for yt-dlp JS runtime support)
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg nodejs ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Create a dedicated non-root user
RUN useradd --create-home --uid 1000 --shell /usr/sbin/nologin appuser

WORKDIR /app

# System ffmpeg is already installed above, so skip the redundant imageio-ffmpeg binary wheel
COPY requirements.txt .
RUN grep -vi '^imageio-ffmpeg' requirements.txt > /tmp/requirements-docker.txt \
    && pip install --upgrade pip \
    && pip install -r /tmp/requirements-docker.txt \
    && rm -f /tmp/requirements-docker.txt

COPY --chown=appuser:appuser backend ./backend
COPY --chown=appuser:appuser static ./static

RUN mkdir -p /app/downloads && chown -R appuser:appuser /app/downloads

USER appuser

# Cloud platforms (Render, Railway, Fly.io) inject PORT automatically
ENV PORT=8000
EXPOSE 8000

CMD ["sh", "-c", "uvicorn backend.main:app --host 0.0.0.0 --port ${PORT}"]
