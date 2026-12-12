#!/bin/bash

set -uo pipefail

SUPERVISOR_CONF=/tmp/supervisord.conf

[ -f "$SUPERVISOR_CONF" ] || exit 1

status=$(/sio2/.venv/bin/supervisorctl -c "$SUPERVISOR_CONF" status 2>&1)
echo "$status"

# Healthy only when every program is RUNNING.
# STARTING/BACKOFF/FATAL/EXITED fail, as does an unreachable supervisord.
[ -n "$status" ] && ! awk '$2 != "RUNNING" { bad = 1 } END { exit !bad }' <<< "$status"
