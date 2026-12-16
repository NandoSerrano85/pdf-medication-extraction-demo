FROM node:22-bookworm-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
ENV MEDEXTRACT_ROOT=/app
COPY pyproject.toml README.md ./
COPY src ./src
COPY config ./config
COPY schema ./schema
COPY data ./data
COPY scripts ./scripts
RUN pip install --no-cache-dir .
COPY --from=web /web/dist ./frontend/dist
EXPOSE 8000
# First start extracts the committed samples offline, then serves the review UI.
CMD ["python", "-m", "medextract", "serve", "--host", "0.0.0.0", "--port", "8000"]
