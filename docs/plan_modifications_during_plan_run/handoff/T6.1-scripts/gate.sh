#!/usr/bin/env bash
# usage: gate.sh <be dir> <port> <round>  — one T6.1 gate round on a fresh restore (fresh.sh): the mobile
# scenario on converted runs 11 and 17, the run-plan lifecycle scenario, the read smoke. Log: gate-round-<round>.log
S="$(cd "$(dirname "$0")" && pwd)"; BE=$1; PORT=$2; ROUND=$3
[[ $PORT =~ ^1816[1-9]$ ]] || { echo "refusing port $PORT" >&2; exit 1; }
LOG="$S/gate-round-$ROUND.log"; exec > >(tee "$LOG") 2>&1
echo "== round $ROUND, $(date -u +%FT%TZ), code $(git -C "$BE" rev-parse --short HEAD)"
t0=$(date +%s.%N)
"$S/fresh.sh" "$BE" "$PORT" || exit 1
echo "== fresh deployment: $(echo "$(date +%s.%N)-$t0" | bc) s"
t=$(date +%s.%N)
"$S/mobile_run.sh" "$BE" "$PORT" "11|2026-11-29" "17|2026-11-30"; m=$?
echo "== mobile scenario rc=$m, $(echo "$(date +%s.%N)-$t" | bc) s"
t=$(date +%s.%N)
(cd "$BE" && RUN_PLAN_ALLOW_DESTRUCTIVE_TEST=1 RUN_PLAN_API_BASE_URL="http://127.0.0.1:$PORT" /home/agonez/be/.venv/bin/python -I tests/live_run_plan_scenarios.py); r=$?
echo "== run-plan scenario rc=$r, $(echo "$(date +%s.%N)-$t" | bc) s"
t=$(date +%s.%N)
python3 -I "$S/read_smoke.py" "http://127.0.0.1:$PORT" | tail -3; s=${PIPESTATUS[0]}
echo "== read smoke rc=$s, $(echo "$(date +%s.%N)-$t" | bc) s"
grep -c ' 500 \| ERROR' "$S/api-$PORT.log" | sed 's/^/== API log 500\/ERROR lines: /'
echo "== round $ROUND total $(echo "$(date +%s.%N)-$t0" | bc) s: mobile rc=$m run-plan rc=$r smoke rc=$s"
[ $m = 0 ] && [ $r = 0 ] && [ $s = 0 ]
