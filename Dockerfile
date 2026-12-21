# syntax=docker/dockerfile:1
#
# The review app. Four stages, so compilers, npm, pip and files that must not
# ship never reach the image that runs:
#   web      builds the frontend
#   build    installs the Python packages, each checked against a hash
#   content  picks the config and data files, leaving out what must not ship
#   runtime  holds only what the server needs, and runs as an unprivileged user
#
# WITH_SAMPLES=0 builds the production image: no synthetic sample packets,
# labels or fixtures. The default keeps them, for the demo.
#
# Base images are pinned by digest. Dependabot proposes the updates.

FROM node:26-bookworm-slim@sha256:4a5807762790d6e489c993634938788d597859e636be4c5219f4f3690119ba2f AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.14-slim-bookworm@sha256:b295aff0442bf828c71e01c8e6f4eab2076635fd84acc31099132efda6baffb7 AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /src
# Every package, direct or not, must match a hash in the lock file.
COPY requirements-lock.txt ./
RUN pip install --require-hashes --no-deps -r requirements-lock.txt
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-deps .

FROM python:3.14-slim-bookworm@sha256:b295aff0442bf828c71e01c8e6f4eab2076635fd84acc31099132efda6baffb7 AS content
ARG WITH_SAMPLES=1
WORKDIR /content
COPY config ./config
COPY schema ./schema
COPY data ./data
# Files removed here never appear in any layer of the final image. The image
# holds no accounts: the stack makes its own on first start.
RUN rm -f config/users.yaml \
    && if [ "$WITH_SAMPLES" != "1" ]; then \
        rm -rf data/samples data/ground_truth data/fixtures data/scorecard \
        && mkdir -p data/samples; \
    fi

FROM python:3.14-slim-bookworm@sha256:b295aff0442bf828c71e01c8e6f4eab2076635fd84acc31099132efda6baffb7 AS runtime
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends tesseract-ocr libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/* \
    # Nothing in this image should be able to raise its own privileges.
    && find / -xdev -perm /6000 -type f -exec chmod a-s {} + \
    && groupadd --gid 10001 medextract \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin medextract \
    && mkdir -p /data/outputs /data/review /data/inbox \
    && chown -R 10001:10001 /data \
    && chmod 700 /data
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY --from=content /content ./
COPY --from=web /web/dist ./frontend/dist
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MEDEXTRACT_ROOT=/app \
    MEDEXTRACT_OUTPUT=/data/outputs \
    MEDEXTRACT_REVIEW=/data/review \
    MEDEXTRACT_INBOX=/data/inbox \
    MED_EXTRACT_PROVIDER=offline \
    HOME=/tmp
USER 10001:10001
EXPOSE 8000
# The compose file supplies the keys, the accounts and the certificate. Without
# them the server refuses to listen on anything but this container itself.
CMD ["python", "-m", "medextract", "serve", "--host", "0.0.0.0", "--port", "8000"]
