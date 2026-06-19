FROM python:3.11-slim AS base

WORKDIR /app

# Install dependencies
COPY pyproject.toml ./
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir .

# Copy source
COPY src/ src/
COPY eval/ eval/

# Non-root user
RUN adduser --disabled-password --no-create-home appuser
USER appuser

# 12-factor: all config via env
ENV APP_ENV=production \
    LOG_LEVEL=INFO \
    PYTHONUNBUFFERED=1

EXPOSE 8000

CMD ["uvicorn", "voyon_agent.api.server:app", "--host", "0.0.0.0", "--port", "8000"]
