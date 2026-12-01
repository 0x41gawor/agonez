#!/usr/bin/env bash
# usage: fresh.sh <be dir> <port>  — (re)create agonez-it-t61, restore the dump copy $T61_DUMP
# (default: dump-2026-11-29.sql next to this script; never commit it), start the API
set -euo pipefail
S="$(cd "$(dirname "$0")" && pwd)"; BE="$1"; PORT="$2"
[[ $PORT =~ ^1816[1-9]$ ]] || { echo "refusing port $PORT" >&2; exit 1; }
"$S/stop_api.sh" "$PORT" || true
(cd "$BE" && AGONEZ_TEST_DB_CONTAINER=agonez-it-t61 scripts/test_db.sh stop) || true
(cd "$BE" && AGONEZ_TEST_DB_CONTAINER=agonez-it-t61 scripts/test_db.sh) > "$S/env-t61.sh"
"$S/q.sh" postgres -q -c "CREATE ROLE kartezjusz" -c "CREATE DATABASE agonez_db"
t=$(date +%s.%N)
docker exec -i agonez-it-t61 psql -X -q -v ON_ERROR_STOP=1 -U postgres -d agonez_db < "${T61_DUMP:-$S/dump-2026-11-29.sql}" > /dev/null
echo "restore: $(echo "$(date +%s.%N)-$t" | bc) s"
t=$(date +%s.%N)
setsid nohup "$S/start_api.sh" "$BE" agonez_db "$PORT" "$S/api-$PORT.log" > "$S/start-$PORT.log" 2>&1 < /dev/null &
for i in $(seq 100); do curl -sf "http://127.0.0.1:$PORT/health/ready" >/dev/null 2>&1 && break; sleep 0.2; done
curl -s "http://127.0.0.1:$PORT/health/ready"; echo
echo "api ready: $(echo "$(date +%s.%N)-$t" | bc) s"; cat "$S/start-$PORT.log"
