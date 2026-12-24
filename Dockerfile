# One image for both the API and the workers.
#
# Base: Microsoft's official Playwright image. It pins the browser build AND the
# system fonts, which is what makes screenshots identical across machines
# (the noise source the Windows-laptop measurements could not control).
# Keep the tag's version equal to the playwright pin below.
FROM mcr.microsoft.com/playwright/python:v1.65.0-noble

WORKDIR /app

# Install dependencies first (cached layer), then the code.
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir "playwright==1.65.0" . \
    && useradd --create-home --uid 10001 sentinel \
    && mkdir -p /data/runs /data/cache && chown -R sentinel /data

# Never run browsers as root.
USER sentinel
ENV UI_SENTINEL_ARTIFACTS_DIR=/data/runs \
    UI_SENTINEL_CACHE_DIR=/data/cache

# Default: the API. docker-compose overrides the command for workers.
CMD ["ui-sentinel", "serve", "--host", "0.0.0.0", "--port", "8000"]
