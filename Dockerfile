FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    MALLOC_ARENA_MAX=2

WORKDIR /app/v4
COPY v4/requirements.txt v4/requirements-render.txt ./
RUN python -m pip install --no-cache-dir -r requirements-render.txt
COPY v4/core ./core
COPY v4/server.py v4/deploy_assets.py v4/demo_wsgi.py ./
COPY v4/data/public ./data/public
RUN adduser --disabled-password --gecos "" appuser \
    && chown -R appuser:appuser /app/v4
USER appuser

EXPOSE 10000
CMD ["sh", "-c", "python -m deploy_assets fetch && unset TRUSTCHAIN_DEMO_ASSET_KEY && exec gunicorn --workers 1 --threads 2 --timeout 120 --bind 0.0.0.0:${PORT:-10000} demo_wsgi:app"]
