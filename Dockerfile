FROM python:3.15-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv==0.11.19 \
    && uv sync --no-cache --frozen --no-dev --no-install-project \
    && pip uninstall --yes uv
RUN useradd --create-home --uid 10001 appuser && chown appuser:appuser /app
COPY --chown=appuser:appuser backend ./backend
COPY --chown=appuser:appuser frontend ./frontend
COPY --chown=appuser:appuser evals/results/latest_summary.json ./evals/results/latest_summary.json
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD ["sh", "-c", ".venv/bin/python -c \"import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.getenv('PORT', '8000') + '/health/ready', timeout=4)\""]
CMD ["sh", "-c", "exec .venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
