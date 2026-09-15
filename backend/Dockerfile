# WebScrape Pro backend.
#
# One image serves both the API and the Celery worker; they differ only in the
# command compose gives them. That keeps the two in lockstep -- a worker running
# different code from the API that queued its job is a nasty class of bug.

# The Debian release is pinned deliberately. Playwright maps the host OS to a
# package list, and it does not recognise Debian 13 (which the unqualified
# `python:3.12-slim` tag now points at). It then falls back to an Ubuntu list
# containing packages Debian has never shipped, and the browser install fails.
FROM python:3.12-slim-bookworm AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

# curl is used by the compose healthcheck; the rest are build-time needs for
# lxml. They are removed again in the same layer to keep the image small.
RUN apt-get update && apt-get install -y --no-install-recommends \
        curl \
        build-essential \
        libxml2-dev \
        libxslt1-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && apt-get purge -y build-essential libxml2-dev libxslt1-dev \
    && apt-get autoremove -y

# Chromium plus its system libraries, for JavaScript-rendered pages. Only
# chromium is installed; Firefox and WebKit would triple the image size for no
# benefit here.
#
# apt-get update has to run again here: --with-deps installs system packages,
# and the lists were cleared by the layer above.
RUN apt-get update \
    && playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

COPY . .

# Run as a non-root user. Chromium is also happier in a sandbox it does not own
# as root, and a compromised scraper should not be root inside its container.
RUN useradd --create-home --uid 10001 scraper \
    && mkdir -p /app/storage/exports \
    && chown -R scraper:scraper /app /ms-playwright
USER scraper

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://localhost:8000/health || exit 1

# --proxy-headers so the rate limiter sees the real client address behind a
# reverse proxy rather than rate-limiting the proxy itself.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
