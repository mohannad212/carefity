# The API, the worker and the cron jobs (prd/11 §2). No PyTorch and no OpenCV: models run in
# the inference image (Dockerfile.inference, F18). A test checks the API never imports them.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY pyproject.toml ./
COPY app ./app
COPY inference ./inference
RUN pip install .

COPY alembic.ini ./
COPY alembic ./alembic
COPY scripts ./scripts
# The training content, released by scripts/seed_exercises.py and scripts/publish_templates.py.
COPY content ./content
COPY models/labels_food101.json models/labels_container.json ./models/
COPY openapi ./openapi

RUN useradd --create-home --uid 10001 carefity
USER carefity
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
