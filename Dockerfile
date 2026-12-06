# syntax=docker/dockerfile:1
# PRAMAAN container. Base images are pinned by digest; Python dependencies by uv.lock (--frozen).
# Build:  docker build -t pramaan:1.0.0 .
# Run:    docker run --rm pramaan:1.0.0            (end-to-end on sample data; writes /app/reports)
#         docker run --rm -v "$PWD/reports:/app/reports" pramaan:1.0.0     (keep the reports)

FROM ghcr.io/astral-sh/uv:0.13.12@sha256:9a080616fc96583cc7014041433121eec66b0e00d255a25b4d9ba81397716fbb AS uv

FROM python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c AS base
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PYTHONUTF8=1 \
    PATH=/app/.venv/bin:$PATH
WORKDIR /app
# dependency layer first (cached unless the lockfile changes)
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY configs ./configs
COPY data/scenarios ./data/scenarios
COPY data/evaluation ./data/evaluation
RUN uv sync --frozen --no-dev

FROM base AS test
RUN uv sync --frozen
COPY tests ./tests
ENTRYPOINT ["uv", "run", "--frozen", "--no-sync", "pytest"]

FROM base AS runtime
RUN useradd --create-home --uid 10001 pramaan && mkdir -p /app/reports /app/data/sample \
    && chown -R pramaan:pramaan /app/reports /app/data
USER pramaan
ENTRYPOINT ["pramaan"]
CMD ["run"]
