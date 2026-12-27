FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /bin/
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 PATH=/app/web/.venv/bin:$PATH
WORKDIR /app/web
COPY solver/pyproject.toml solver/README.md /app/solver/
COPY solver/lad_solver /app/solver/lad_solver
COPY web/pyproject.toml web/uv.lock ./
RUN uv sync --frozen --no-dev
COPY web ./
RUN LAD_SECRET_KEY=build python manage.py collectstatic --noinput && useradd --system lad
USER lad
EXPOSE 8000
CMD ["gunicorn", "config.wsgi", "--bind", "0.0.0.0:8000", "--workers", "2", "--threads", "4", "--access-logfile", "-"]
