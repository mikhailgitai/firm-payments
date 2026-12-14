FROM python:3.13-slim AS api
WORKDIR /service
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY pyproject.toml requirements.lock ./
COPY examples/*.json examples/
COPY app app
RUN --mount=type=cache,target=/root/.cache/pip pip install -c requirements.lock .
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--limit-concurrency", "64", "--no-access-log"]

FROM api AS test
RUN --mount=type=cache,target=/root/.cache/pip pip install -c requirements.lock ".[test]"
COPY tests tests
COPY README.md ./
COPY examples/seed.sql examples/
CMD ["python", "-m", "pytest"]
