#!/usr/bin/env bash
# usage: mobile_run.sh <be dir> <port> <run_id>|<date> ...  — the committed mobile scenario per converted run
S="$(cd "$(dirname "$0")" && pwd)"; BE=$1; port=$2; shift 2
[[ $port =~ ^1816[1-9]$ ]] || { echo "refusing port $port" >&2; exit 1; }
rc_all=0
for spec in "$@"; do
  id=${spec%|*}; d=${spec#*|}; name=$("$S/q.sh" agonez_db -At -c "SELECT name FROM exec.plan_runs WHERE id=$id")
  start=$(date +%s.%N)
  out=$(cd "$BE" && MOBILE_API_ALLOW_DESTRUCTIVE_TEST=1 MOBILE_API_BASE_URL="http://127.0.0.1:$port" MOBILE_TEST_DATE="$d" MOBILE_TEST_PLAN_RUN="$name" MOBILE_TEST_PREPARE_PRESCRIPTIONS=1 /home/agonez/be/.venv/bin/python -I tests/live_mobile_execution_api_scenarios.py 2>&1); rc=$?
  [ $rc = 0 ] || rc_all=1
  printf 'run %s (date %s): rc=%s %.1fs | %s\n' "$id" "$d" "$rc" "$(echo "$(date +%s.%N)-$start" | bc)" "$(echo "$out" | tail -4 | paste -sd'|' | cut -c1-1500)"
done
exit $rc_all
