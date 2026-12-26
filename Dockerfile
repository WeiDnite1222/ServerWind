FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.9.15 /uv /usr/local/bin/uv

WORKDIR /app

COPY pyproject.toml uv.lock ./

RUN uv sync --locked --no-dev --no-cache --python /usr/local/bin/python

COPY main.py constant.py ./
COPY helpers/*.py ./helpers/
COPY modules/*.py ./modules/

WORKDIR /app/data
COPY resources/ ./resources/

CMD ["/app/.venv/bin/python", "/app/main.py"]
