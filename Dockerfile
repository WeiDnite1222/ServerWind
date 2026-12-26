FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.9.15 /uv /usr/local/bin/uv

WORKDIR /app

COPY pyproject.toml uv.lock ./

RUN uv sync --locked --no-dev --no-cache --python /usr/local/bin/python

COPY main.py helper.py settings.py shared.py ./
COPY utils/ ./utils/

RUN mkdir -p /app/data

WORKDIR /app/data

CMD ["/app/.venv/bin/python", "/app/main.py"]
