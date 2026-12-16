FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY pipeline ./pipeline
COPY simulator ./simulator
COPY sql ./sql

RUN useradd --create-home app
USER app

# Overridden per service in docker-compose.yml
CMD ["python", "-m", "pipeline.ingest"]
