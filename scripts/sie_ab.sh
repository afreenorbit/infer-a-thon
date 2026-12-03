#!/usr/bin/env bash
# With vs without SIE, one run at a time (CPU load changes flakiness).
# usage: scripts/sie_ab.sh BUDGET_USD case:mode:rep ...
#   case in mixing|failedworker|issue6973|issue6999, mode in sie|nosie.
# Reports -> bench/results/sie_ab/<case>_<mode>_<rep>.json; stops before a run once spend >= budget.
set -u
cd "$(dirname "$0")/.."
P=${HH_PY:-$HOME/heisenhound-work/hh-venv/Scripts/python}
W=$HOME/heisenhound-work/wt
OUT=bench/results/sie_ab
mkdir -p "$OUT/cli"
BUDGET=$1
shift
export PYTHONIOENCODING=utf-8 HH_MAX_USD=0.9

spent() {
  "$P" -c "import json,glob; print(round(sum(json.load(open(f)).get('llm_cost_usd') or 0 for f in glob.glob('$OUT/*.json')),4))"
}

for spec in "$@"; do
  IFS=: read -r c m r <<<"$spec"
  s=$(spent)
  echo "spent so far \$$s"
  if ! "$P" -c "import sys; sys.exit(0 if $s < $BUDGET else 1)"; then echo "BUDGET STOP before $spec"; exit 3; fi
  case $c in
    mixing)       log=bench/replay/mixing_clients/ci.log; t=distributed/tests/test_client.py::test_mixing_clients_same_scheduler; repo=$W/mixing; n=30;;
    failedworker) log=bench/logs/failed_worker.local.log; t=distributed/tests/test_actor.py::test_failed_worker; repo=$W/failed_worker; n=30;;
    issue6973)    log=bench/real/issue_6973/ci.log; t=distributed/tests/test_client.py::test_upload_directory; repo=$W/cmp6973; n=20;;
    issue6999)    log=bench/real/issue_6999/ci.log; t=distributed/tests/test_steal.py::test_steal_reschedule_reset_in_flight_occupancy; repo=$W/issue6999; n=20;;
    *) echo "unknown case $c"; exit 2;;
  esac
  flag=--sie
  if [ "$m" = nosie ]; then flag=--no-sie; fi
  name=${c}_${m}_${r}
  echo "START $name $(date +%H:%M:%S)"
  "$P" -m heisenhound.cli run "$log" --test "$t" --repo "$repo" --runs "$n" --max-attempts 4 $flag --yes --no-commit \
      --out "$OUT/$name.json" > "$OUT/cli/$name.txt" 2>&1
  rc=$?
  echo "END $name exit=$rc $("$P" -c "import json;d=json.load(open('$OUT/$name.json'));print(d['status'],d['llm_cost_usd'],round(d['seconds']))" 2>&1)"
  if [ -n "$(git -C "$repo" status --porcelain)" ]; then echo "DIRTY $repo"; exit 4; fi
done
echo "ALL DONE spent \$$(spent)"
