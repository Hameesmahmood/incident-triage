FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml ./
COPY shop ./shop
RUN pip install --no-cache-dir . && useradd --system app
USER app
