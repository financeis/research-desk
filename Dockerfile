# Research Desk web server only: python -m research_desk web.
# Collection, tagging and the daily price/flow jobs stay on the PC (docs/operations.md, "웹 서버 컨테이너").
#
#   docker build -t research-desk-web .
#   docker compose up -d          (compose.yaml: .env, volumes, 127.0.0.1:8520 only)
#
# The image holds no secret: .dockerignore keeps .env*, sessions/, reports/, backups/ and
# kis_devlp.yaml out of the build, and the settings arrive as environment variables when it runs.

# 1. The screen: frontend/ -> frontend/dist (Vite needs Node 20.19+ or 22.12+).
FROM node:22-bookworm-slim AS screen
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# 2. The web server: the research_desk source under /app (not installed into site-packages).
FROM python:3.11-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
# constraints.txt pins every package to the version the test suite passed with on the PC.
COPY requirements.txt requirements-workspace.txt constraints.txt ./
RUN pip install -r requirements-workspace.txt -c constraints.txt

# A user without root rights runs the server. /data holds what must outlive the container (the
# PDF cache and the favorites file); compose mounts named volumes there, and an empty named volume
# takes this folder's owner on first use, so the server can write to it.
RUN groupadd --system --gid 10001 desk \
 && useradd --system --uid 10001 --gid desk --home-dir /home/desk --create-home \
            --shell /usr/sbin/nologin desk \
 && mkdir -p /data/reports /data/favorites \
 && chown -R desk:desk /data

COPY research_desk/ research_desk/
COPY docs/stock_data/ docs/stock_data/
COPY --from=screen /build/frontend/dist/ frontend/dist/

# Inside a container the server must listen on every address of the container to be reached
# through the published port. The web command then refuses to start without WEB_AUTH_USERS
# (exit 4). compose.yaml sets these again so a PC .env cannot override them.
ENV WEB_HOST=0.0.0.0 \
    STORAGE_BASE_DIR=/data/reports \
    FAVORITES_PATH=/data/favorites/favorites.json \
    KRX_CSV_PATH=/app/docs/stock_data/KRX_stocks_data.csv

USER desk
EXPOSE 8520

# GET /api/health is the one address open without a login. Exit 0 = healthy, 1 = unhealthy.
# It asks the container's own address directly, never through a proxy the .env may set, and a
# blank WEB_PORT is the default port (as for the web command). --start-interval needs Docker
# Engine 25.0 or later. research_desk/tests/test_dockerfile.py runs this exact line.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --start-interval=2s --retries=3 \
  CMD ["python", "-c", "import os, sys, urllib.request; port = (os.environ.get('WEB_PORT') or '').strip() or '8520'; answer = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f'http://127.0.0.1:{port}/api/health', timeout=4); sys.exit(0 if answer.status == 200 else 1)"]

CMD ["python", "-m", "research_desk", "web"]
