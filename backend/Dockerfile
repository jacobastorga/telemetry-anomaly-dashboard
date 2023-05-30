FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY telemetry ./telemetry
RUN pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu .
# One worker only: the scoring loop and the event stream live in the process.
CMD ["uvicorn", "telemetry.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
