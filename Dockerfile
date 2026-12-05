FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY scripts/ ./scripts/
COPY schemas/ ./schemas/

RUN mkdir -p /app/data/raw /app/data/processed \
    && useradd --uid 10001 --create-home snowmap \
    && chown -R snowmap:snowmap /app

USER snowmap

ENTRYPOINT ["python", "scripts/run_snodas_cloud.py"]
