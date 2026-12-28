FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    CATALOGS_DIR=/data/catalogs \
    SHARING_DIR=/data/sharing
WORKDIR /app

COPY requirements.txt ./
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt \
    && groupadd --system --gid 10001 cloud \
    && useradd --system --uid 10001 --gid cloud --no-create-home cloud \
    && mkdir -p /data/catalogs /data/sharing \
    && chown -R cloud:cloud /data \
    && chmod 0700 /data /data/catalogs /data/sharing

COPY --chown=cloud:cloud src/ src/
COPY --chown=cloud:cloud static/ static/
COPY --chown=cloud:cloud alembic.ini ./
USER cloud
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
