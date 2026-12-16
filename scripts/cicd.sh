#!/usr/bin/env bash
# CI/CD for the workstation: every few minutes look at GitHub; when main has new commits, pull (fast-forward only),
# rebuild and restart. Never commits or pushes. Skips (and says so) if there are local edits that would be lost.
#   cicd.sh printdesk | batsy
set -uo pipefail
export PATH=$HOME/.local/node/bin:/usr/bin:/bin
LOG=$HOME/.local/share/batsy/cicd.log
exec 9>"/tmp/cicd-$1.lock"; flock -n 9 || exit 0
log(){ echo "$(date '+%F %T') [$1] $2" >>"$LOG"; }

case "${1:-}" in
printdesk)
  cd ~/printdesk-pro-src || exit 1
  git fetch -q origin main 2>>"$LOG" || { log printdesk "fetch failed"; exit 0; }
  old=$(git rev-parse HEAD); new=$(git rev-parse origin/main)
  [ "$old" = "$new" ] && exit 0
  # .next is tracked in this repo, so a local build always dirties it: that alone is not a reason to stop.
  if [ -n "$(git status --porcelain | grep -v ' \.next/')" ]; then log printdesk "local edits, not pulling $new"; exit 0; fi
  git checkout -q -- .next 2>/dev/null
  git merge -q --ff-only origin/main 2>>"$LOG" || { log printdesk "cannot fast-forward"; exit 0; }
  log printdesk "pulled $old -> $new"
  if git diff --name-only "$old" "$new" | grep -q '^package-lock.json$'; then npm ci --no-audit --no-fund >>"$LOG" 2>&1; fi
  build(){ npm run build >>"$LOG" 2>&1; }
  if build; then
    systemctl --user restart dreamforge
    for i in $(seq 1 20); do sleep 3; curl -fs -o /dev/null http://127.0.0.1:3000/ && { log printdesk "deployed $new"; exit 0; }; done
  fi
  log printdesk "FAILED at $new, rolling back to $old"
  git reset -q --hard "$old"; build; systemctl --user restart dreamforge
  ;;
batsy)
  cd ~/batsy || exit 1
  git fetch -q origin main 2>>"$LOG" || { log batsy "fetch failed"; exit 0; }
  old=$(git rev-parse HEAD); new=$(git rev-parse origin/main)
  [ "$old" = "$new" ] && exit 0
  git merge -q --ff-only origin/main 2>>"$LOG" || { log batsy "local edits or diverged, not pulling $new"; exit 0; }
  log batsy "pulled $old -> $new"
  files=$(git diff --name-only "$old" "$new")
  echo "$files" | grep -q '^pyproject.toml$\|^requirements' && ~/.local/share/batsy/venv/bin/pip install -q -e . >>"$LOG" 2>&1
  echo "$files" | grep -q '\.py$\|^pyproject.toml$' || { log batsy "no code change, no restart"; exit 0; }
  ~/.local/share/batsy/venv/bin/python -m compileall -q batsy >/dev/null 2>&1 || { log batsy "does not compile, NOT restarting"; exit 0; }
  sup=$(ps -eo pid,args | awk '/[v]env\/bin\/batsy run$/{print $1}')
  [ -n "$sup" ] && kill $sup
  timeout 60 bash -c 'until ! ps -eo args | grep -q "[-]m batsy run --worker"; do sleep 2; done'
  sleep 5
  setsid nohup ~/.local/share/batsy/venv/bin/batsy run >/tmp/batsy-run.out 2>&1 </dev/null & disown
  for i in $(seq 1 30); do sleep 3; curl -fs -o /dev/null http://localhost:8765/app/sw.js && { log batsy "restarted on $new"; exit 0; }; done
  log batsy "restart did not come back, look at it"
  ;;
esac
