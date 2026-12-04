# Talecast site (web/) for hosting. Build from the repo root:
#
#   docker build -f web/Dockerfile -t talecast-web .
#   docker run -p 5000:5000 -e MYDM_DATABASE_URL=postgresql+psycopg://... talecast-web
#
# Only the site and the game files it imports go in (web/talecast_web/game.py is
# the one place the site reaches into the game code). The game server itself,
# the dice server and Kokoro are not in this image.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY web/requirements.txt web/requirements-hosted.txt web/
RUN python -m pip install -r web/requirements-hosted.txt

# The game files the site imports or reads.
COPY skills/dnd/display/sheet.py \
     skills/dnd/display/seat_ticket.py \
     skills/dnd/display/cast.py \
     skills/dnd/display/display_config.py \
     skills/dnd/display/tts.py \
     skills/dnd/display/runtime_paths.py \
     skills/dnd/display/
COPY skills/dnd/display/static/ skills/dnd/display/static/
COPY skills/dnd/scripts/paths.py skills/dnd/scripts/utf8io.py skills/dnd/scripts/
COPY skills/dnd/data/creation_*.json skills/dnd/data/
COPY skills/dnd/templates/ skills/dnd/templates/

# The site.
COPY web/alembic.ini web/
COPY web/migrations/ web/migrations/
COPY web/talecast_web/ web/talecast_web/
COPY web/templates/ web/templates/
COPY web/static/ web/static/

# Campaign folders, the runtime folder (generated keys) and the default SQLite
# file live under /data, never in the code folder. Mount a volume there.
RUN useradd --create-home --uid 10001 talecast \
    && mkdir -p /data \
    && chown talecast:talecast /data
VOLUME ["/data"]

ENV DND_CAMPAIGN_ROOT=/data \
    MYDM_HOST=0.0.0.0 \
    MYDM_COOKIE_SECURE=1 \
    MYDM_COMPANION=none \
    PORT=5000

USER talecast
WORKDIR /app/web
EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request, sys; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT', '5000'), timeout=4); sys.exit(0)" || exit 1

CMD ["sh", "-c", "MYDM_PORT=\"${PORT:-5000}\" exec python -m talecast_web"]
