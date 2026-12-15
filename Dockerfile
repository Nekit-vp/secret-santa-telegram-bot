# syntax=docker/dockerfile:1

FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DB_PATH=/data/database.db \
    BOT_HEALTH_FILE=/tmp/saintbot-polling-ready

WORKDIR /app

# System deps (curl for health/debug, no extra packages required now)
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /data
HEALTHCHECK --interval=5s --timeout=3s --start-period=45s --retries=3 \
    CMD ["python", "-m", "src.app.polling_health"]

CMD ["python", "main.py"]
