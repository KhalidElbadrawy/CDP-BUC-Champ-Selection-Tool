# CDP Champion Selection Tool: one container, one process, all data on a volume at /var/data.
# Build: docker build -t cdp-champion-selection .        Run: see docker-compose.yml and DEPLOY.md
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
RUN groupadd --system --gid 10001 cdp \
 && useradd --system --uid 10001 --gid cdp --home-dir /app --shell /usr/sbin/nologin cdp

COPY requirements.txt .
# Networks that inspect TLS: pass your organisation's CA for this step only (it is not stored in the image):
#   docker build --secret id=pip_ca,src=/path/to/corporate-ca.pem -t cdp-champion-selection .
RUN --mount=type=secret,id=pip_ca,required=false \
    if [ -s /run/secrets/pip_ca ]; then export PIP_CERT=/run/secrets/pip_ca; fi; \
    pip install -r requirements.txt

COPY app ./app
RUN mkdir -p /var/data && chown cdp:cdp /var/data

# Fixed for the container; everything else comes from the env file (deploy/cdp.env.example).
ENV CDP_ENV=production \
    CDP_DB=/var/data/cdp.sqlite3 \
    CDP_UPLOAD_DIR=/var/data/uploads \
    CDP_JOBS_EVERY_HOURS=24 \
    FORWARDED_ALLOW_IPS=*

USER cdp
VOLUME ["/var/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request, sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"

# One worker: the tool keeps its data in SQLite and runs its daily jobs in-process.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--workers", "1"]
