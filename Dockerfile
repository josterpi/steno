FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /bin/uv
WORKDIR /app
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1

COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

# The container runs as the journal's owner, whatever UID that is, so the
# volume mounted here has to be writable by any user.
RUN install -d -m 1777 /state

ENV JOURNAL_DIR=/journal JOURNAL_STATE_DIR=/state JOURNAL_HOST=0.0.0.0
USER 1000:1000
CMD ["/app/.venv/bin/journal"]
