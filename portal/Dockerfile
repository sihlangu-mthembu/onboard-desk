# Client portal: React front end + FastAPI + the Go rules engine, one small image. Build from the repo root:
#   docker build -f portal/Dockerfile -t onboard-desk-portal .
FROM node:22-alpine AS web
WORKDIR /web
COPY portal/web/package.json portal/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY portal/web/ ./
RUN npm run build

FROM golang:1.24-alpine AS rules
WORKDIR /src
COPY validator/ ./
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /validator .

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORTAL_MODE=demo
WORKDIR /app
COPY portal/api/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY portal/api/app.py portal/api/telemetry.py ./
COPY --from=rules /validator ./bin/validator
COPY tests/fixtures/extractions_r12102336.json ./data/samples.json
COPY agent/explain.json ./data/explain.json
COPY --from=web /web/dist ./static
RUN useradd --uid 10001 --no-create-home portal
USER 10001
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/healthz')"
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
