# Van Planner: web app (FastAPI + ADK agents) for Cloud Run.
#
#   gcloud run deploy van-planner --source . --region us-central1 \
#     --set-env-vars GOOGLE_CLOUD_PROJECT=<project>,GOOGLE_GENAI_USE_VERTEXAI=TRUE,COUNTY_FIPS=17031
#
# The service account needs BigQuery Data Viewer + Job User on the project and Vertex AI User.
FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    GOOGLE_GENAI_USE_VERTEXAI=TRUE \
    ADK_MODEL_LOCATION=global

COPY agent/requirements.txt /app/agent/requirements.txt
RUN pip install --no-cache-dir -r /app/agent/requirements.txt

COPY agent /app/agent
COPY ui /app/ui

EXPOSE 8080

CMD ["sh", "-c", "uvicorn ui.app:app --host 0.0.0.0 --port ${PORT:-8080}"]
