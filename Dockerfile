FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    HF_HOME=/models \
    PATH=/opt/venv/bin:$PATH

RUN pip install --no-cache-dir uv==0.13.14 \
    && useradd --create-home --uid 1000 app \
    && mkdir -p /models && chown app /models

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --extra ml --no-install-project

COPY alembic.ini ./
COPY migrations ./migrations
COPY scripts ./scripts
COPY synoesis ./synoesis
RUN uv sync --frozen --no-dev --extra ml

USER app
CMD ["uvicorn", "synoesis.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
