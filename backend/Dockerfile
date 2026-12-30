FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml ./
COPY triage ./triage
# The image comes without Python's own compiled files, and the app's user can't write them: every start would
# compile them again.
RUN pip install --no-cache-dir . && python -m compileall -q /usr/local/lib/python3.13 && useradd --system app
USER app
EXPOSE 8000
CMD ["uvicorn", "triage.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
