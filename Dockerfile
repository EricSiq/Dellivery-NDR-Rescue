FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv==0.14.0 && uv sync --frozen --no-dev --no-install-project
COPY backend ./backend
COPY frontend ./frontend
RUN useradd --create-home --uid 10001 appuser && chown -R appuser:appuser /app
USER appuser
EXPOSE 8000
CMD ["sh", "-c", "exec .venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
