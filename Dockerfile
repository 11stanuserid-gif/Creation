FROM mcr.microsoft.com/playwright/python:v1.47.0-jammy

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    NO_WIZARD=1 \
    APP_DATA_DIR=/data

WORKDIR /app

# extra system deps (zip/curl useful for debugging)
RUN apt-get update && apt-get install -y --no-install-recommends \
      curl ca-certificates xvfb unzip \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /data /app/logs /app/screens /app/accounts

EXPOSE 8000
# NOTE: Docker VOLUME declare mat karo — Railway volumes use karta hai,
# aur Railway builder VOLUME instruction reject karta hai.

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
  CMD curl -fsS http://localhost:${PORT:-8000}/healthz || exit 1

CMD ["python", "-m", "app.main"]
