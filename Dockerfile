# ClaimSense co-pilot API image. Same image runs locally (docker compose) and on ECS Fargate (ADR-007).

# ---- build: produce wheels for the app and its dependencies ----
FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /src
COPY pyproject.toml ./
COPY src ./src
RUN pip wheel --wheel-dir /wheels .

# ---- runtime: minimal, non-root ----
FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    CLAIMSENSE_DATA_DIR=/app/data/synthetic \
    CLAIMSENSE_CLAUSE_CORPUS=/app/evals/fixtures/policy_clauses.json

RUN useradd --create-home --uid 10001 app
WORKDIR /app

COPY --from=build /wheels /wheels
RUN pip install /wheels/*.whl && rm -rf /wheels

# Synthetic data and the evaluation suite ship with the image (no production data, ever).
COPY data/synthetic ./data/synthetic
COPY evals ./evals
RUN mkdir -p /app/var /app/reports && chown -R app:app /app/var /app/reports

USER app
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"
CMD ["uvicorn", "claimsense.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
