#!/usr/bin/env bash
# Local demo: isolated PostgreSQL 18 (.localdb/, port 5433), API (:8000) and widget page (:5500).
#   scripts/demo.sh setup   database, schema, demo data and .env (safe to repeat)
#   scripts/demo.sh start   setup + API + widget demo page
#   scripts/demo.sh stop    stop what this script started
# It only talks to 127.0.0.1 and never touches another PostgreSQL server (such as :5432).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOCAL="$ROOT/.localdb"
PGDATA_DIR="$LOCAL/pgdata"
RUN="$LOCAL/run"
LOGS="$LOCAL/logs"
SITE="$LOCAL/site"
PGBIN="${PGBIN:-/opt/homebrew/opt/postgresql@18/bin}"
PG_PORT=5433
API_PORT=8000
SITE_PORT=5500

# libpq variables could silently redirect connections to another server.
unset PGHOST PGHOSTADDR PGPORT PGDATABASE PGUSER PGPASSWORD PGSERVICE PGSERVICEFILE PGOPTIONS PGDATA
# The demo uses only the key written in .env: a Gemini key exported in the developer's shell
# would otherwise win over it, because process variables beat .env.
unset GEMINI_API_KEY GOOGLE_API_KEY GOOGLE_APPLICATION_CREDENTIALS
# These override whatever .env says, so the demo can never reach a remote database.
export DATABASE_URL="postgresql://agente@127.0.0.1:$PG_PORT/agente"
export ORDERS_DATABASE_URL="postgresql://agente_ro:agente_ro@127.0.0.1:$PG_PORT/agente"
export ENVIRONMENT=local
export INTEGRATIONS_SANDBOX=true
export CORS_ALLOWED_ORIGINS="http://localhost:$SITE_PORT,http://127.0.0.1:$SITE_PORT"

die() { echo "ERROR: $*" >&2; exit 1; }

port_busy() { lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1; }

python_bin() {
  local venv
  venv="$(cd "$ROOT" && poetry env info -p 2>/dev/null)" || true
  [ -n "$venv" ] && [ -x "$venv/bin/python" ] || die "no Poetry environment: run 'poetry install'"
  echo "$venv/bin/python"
}

pg() { LC_ALL=en_US.UTF-8 "$PGBIN/$@"; }

query() { pg psql -X -h 127.0.0.1 -p "$PG_PORT" -U agente -d postgres -tAc "$1"; }

start_postgres() {
  [ -x "$PGBIN/pg_ctl" ] || die "PostgreSQL 18 not found in $PGBIN"
  if [ ! -f "$PGDATA_DIR/PG_VERSION" ]; then
    pg initdb -D "$PGDATA_DIR" -U agente -A trust -E UTF8 --locale=C \
      --locale-provider=builtin --builtin-locale=C.UTF-8 >"$LOGS/initdb.log" \
      || die "initdb failed, see $LOGS/initdb.log"
  fi
  if ! pg pg_ctl -D "$PGDATA_DIR" status >/dev/null 2>&1; then
    ! port_busy "$PG_PORT" || die "port $PG_PORT is used by another process"
    pg pg_ctl -D "$PGDATA_DIR" -l "$LOGS/postgres.log" -w \
      -o "-p $PG_PORT -c listen_addresses=127.0.0.1 -c unix_socket_directories=''" start \
      >/dev/null || die "PostgreSQL did not start, see $LOGS/postgres.log"
  fi
  [ "$(query 'SHOW data_directory')" = "$PGDATA_DIR" ] \
    || die "the server on port $PG_PORT is not the demo cluster"
  if [ "$(query "SELECT 1 FROM pg_database WHERE datname = 'agente'")" != "1" ]; then
    pg createdb -h 127.0.0.1 -p "$PG_PORT" -U agente agente
  fi
}

setup() {
  local py
  py="$(python_bin)"
  mkdir -p "$LOGS" "$RUN" "$SITE"
  cd "$ROOT"
  "$py" -m app.db.demo env
  start_postgres
  "$py" -m app.db --profile local --seed
  if [ -n "$("$py" -m app.db.demo get GEMINI_API_KEY)" ]; then
    echo "Ingesting the knowledge base (calls the Gemini API)..."
    "$py" -m app.knowledge || echo "WARNING: knowledge ingestion failed; the demo still starts" >&2
  else
    echo "GEMINI_API_KEY is not set: add it to .env to ingest the knowledge base and get answers"
  fi
}

# is_ours <name> <expected command fragment>: the recorded pid still runs what we launched.
is_ours() {
  local pidfile="$RUN/$1.pid"
  [ -f "$pidfile" ] && ps -p "$(cat "$pidfile")" -o command= 2>/dev/null | grep -qF -- "$2"
}

stop_process() {
  local name="$1" fragment="$2" pid
  if is_ours "$name" "$fragment"; then
    pid="$(cat "$RUN/$name.pid")"
    kill "$pid"
    for _ in $(seq 1 50); do
      kill -0 "$pid" 2>/dev/null || break
      sleep 0.2
    done
    echo "$name stopped"
  fi
  rm -f "$RUN/$name.pid"
}

build_widget() {
  cd "$ROOT/widget"
  [ -x node_modules/.bin/esbuild ] || npm ci
  npm run build
  cp dist/ai-chat-agent.js "$SITE/ai-chat-agent.js"
  cd "$ROOT"
}

start() {
  local py key
  setup
  py="$(python_bin)"
  key="$("$py" -m app.db.demo get DEMO_API_KEY)"
  [ -n "$key" ] || die "your .env has no DEMO_API_KEY. Add it and its SHA-256 as the 'demo' entry \
of AUTH_API_KEYS, or move .env aside so a new one is generated"
  [[ "$key" =~ ^[A-Za-z0-9_-]+$ ]] || die "DEMO_API_KEY may only contain letters, digits, _ and -"

  stop_process api "uvicorn app.main:app"
  stop_process site "http.server $SITE_PORT"
  ! port_busy "$API_PORT" || die "port $API_PORT is used by another process"
  ! port_busy "$SITE_PORT" || die "port $SITE_PORT is used by another process"

  build_widget
  cp "$ROOT/demo/index.html" "$SITE/index.html"
  (umask 077 && printf 'window.DEMO_CONFIG = { apiUrl: "http://localhost:%s", apiKey: "%s" };\n' \
    "$API_PORT" "$key" >"$SITE/config.js")

  nohup "$py" -m uvicorn app.main:app --host 127.0.0.1 --port "$API_PORT" \
    </dev/null >"$LOGS/api.log" 2>&1 &
  echo $! >"$RUN/api.pid"
  nohup "$py" -m http.server "$SITE_PORT" --bind 127.0.0.1 --directory "$SITE" \
    </dev/null >"$LOGS/site.log" 2>&1 &
  echo $! >"$RUN/site.pid"

  for _ in $(seq 1 60); do
    if is_ours api "uvicorn app.main:app" \
      && curl -fsS "http://127.0.0.1:$API_PORT/health" >/dev/null 2>&1; then
      cat <<URLS

Demo page:     http://localhost:$SITE_PORT
Admin panel:   http://localhost:$API_PORT/admin/ui
Demo API key:  $key
Logs:          $LOGS
Stop with:     scripts/demo.sh stop
URLS
      return 0
    fi
    sleep 0.5
  done
  tail -n 20 "$LOGS/api.log" >&2
  stop
  die "the API did not become healthy"
}

stop() {
  stop_process api "uvicorn app.main:app"
  stop_process site "http.server $SITE_PORT"
  if [ -f "$PGDATA_DIR/PG_VERSION" ] && pg pg_ctl -D "$PGDATA_DIR" status >/dev/null 2>&1; then
    pg pg_ctl -D "$PGDATA_DIR" -m fast -w stop >/dev/null
    echo "demo PostgreSQL stopped"
  fi
}

case "${1:-}" in
  setup) setup ;;
  start) start ;;
  stop) stop ;;
  *)
    echo "usage: $0 {setup|start|stop}" >&2
    exit 2
    ;;
esac
