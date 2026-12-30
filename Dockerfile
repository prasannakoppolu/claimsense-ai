# ClaimSense image. One image, two services (CLAIMSENSE_SERVICE=api | data-access).
# Same image runs locally (docker compose) and on ECS Fargate (ADR-007).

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
    CLAIMSENSE_CLAUSE_CORPUS=/app/evals/fixtures/policy_clauses.json \
    CLAIMSENSE_SERVICE=api \
    PORT=8000

RUN useradd --create-home --uid 10001 app
WORKDIR /app

COPY --from=build /wheels /wheels
RUN pip install /wheels/*.whl && rm -rf /wheels

# Synthetic data and the evaluation suite ship with the image (no production data, ever).
COPY data/synthetic ./data/synthetic
COPY data/client_sample ./data/client_sample
COPY evals ./evals
RUN mkdir -p /app/var/audit /app/reports && chown -R app:app /app/var /app/reports

USER app
EXPOSE 8000 8001
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request as u; u.urlopen('http://127.0.0.1:' + os.environ['PORT'] + '/healthz', timeout=2)"
CMD ["python", "-m", "claimsense.serve"]
