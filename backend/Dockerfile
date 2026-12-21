FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml ./
COPY triage ./triage
RUN pip install --no-cache-dir . && useradd --system app
USER app
EXPOSE 8000
CMD ["uvicorn", "triage.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
