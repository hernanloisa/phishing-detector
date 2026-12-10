# TFI: one image for every process of the phishing service. The code is the
# same; the command decides what runs:
#   API (default)      python -m service.api
#   stream consumer    python -m stream.consumer
#   DNS enrichment     python -m stream.enrich
#   schema migration   python -m db.migrate
#   versions in the DB python -m db.storage register-all | activate <version>
#
# The model is NOT inside the image: it is data, versioned in the registry (Cloud Storage in the cluster). It is mounted at /registry and MODEL_VERSION
# chooses it, so a new model needs no new image and CI can build this image without the dataset. The known-domains list is mounted at /data the same way.

# No HEALTHCHECK here: the consumer and the enrichment have no /healthz, so the check is defined per process (Compose healthcheck, Kubernetes probes).

# Exact version: 3.12-slim changes with every patch and the same Dockerfile could build a different image.
FROM python:3.12.16-slim

# LightGBM needs the OpenMP runtime (libgomp1); nothing else from apt.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Dependencies first: this layer is reused while requirements.txt does not change.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Only the code that runs in production (no analysis/, no tests/).
COPY core/ core/
COPY training/ training/
COPY service/ service/
COPY db/ db/
COPY stream/ stream/
COPY labels/ labels/

# Non-root user: an exploited process gets uid 1000, not root.
RUN useradd --create-home --uid 1000 appuser
USER appuser

ENV PYTHONUNBUFFERED=1 \
    PORT=8080 \
    REGISTRY_DIR=/registry \
    KNOWN_DOMAINS_FILE=/data/known_domains.txt
EXPOSE 8080

CMD ["python", "-m", "service.api"]
