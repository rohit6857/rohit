# CBAM Desk web app. Build from the CBAM folder:  docker build -t cbam-desk .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    CBAM_STORAGE=/data HOST=0.0.0.0 PORT=8000 CBAM_HTTPS_ONLY=1

WORKDIR /app
# Source trees are kept (editable installs) so the worked example and sample bills stay reachable.
COPY ["DOCUMENT EXTRACTOR", "/app/DOCUMENT EXTRACTOR"]
COPY ["ENERGY SAVINGS FINDER", "/app/ENERGY SAVINGS FINDER"]
COPY PLATFORM /app/PLATFORM
RUN pip install -e "/app/DOCUMENT EXTRACTOR" -e "/app/ENERGY SAVINGS FINDER" -e "/app/PLATFORM[postgres]" \
 && useradd --create-home --uid 10001 cbam && mkdir -p /data && chown cbam /data

USER cbam
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import os,urllib.request;urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/healthz')"
CMD ["cbam-report", "start"]
