# Backend image: API (8106) and voice server (8206) share it; compose picks the command.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app/backend
COPY backend/pyproject.toml ./
COPY backend/callpilot ./callpilot
RUN pip install ".[local]"
COPY backend/tests ./tests
COPY scripts /app/scripts
# Models are downloaded on first start into the mounted /app/models volume (scripts/download_models.py).
ENV MODELS_DIR=/app/models RECORDINGS_DIR=/app/data/recordings
EXPOSE 8106 8206
CMD ["uvicorn", "callpilot.api.main:app", "--host", "0.0.0.0", "--port", "8106"]
