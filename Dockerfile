# Self-contained CPU-only Dockerfile for Render (Free Tier) & HF Spaces
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=10000

WORKDIR /app

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ .

# Stream & ingest DataMeet Indian Railways JSONs into SQLite at build time,
# keeping the GitHub repo under 1 MB and removing raw JSONs in the same layer.
RUN python scripts/download_data.py --out-dir /tmp/rail_data \
    && python scripts/ingest.py --data-dir /tmp/rail_data \
    && rm -rf /tmp/rail_data \
    && useradd --create-home --shell /bin/sh appuser \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 10000

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000}"]
