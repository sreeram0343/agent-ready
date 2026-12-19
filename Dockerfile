FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . && useradd --create-home agentready
COPY alembic.ini ./
COPY migrations ./migrations
USER agentready
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn agentready.api:create_app --factory --host 0.0.0.0 --port 8000 --no-access-log"]
