#!/bin/bash

set -e
set -o pipefail
set -x

SUPERVISOR_CONF=/tmp/supervisord.conf
rm -f "$SUPERVISOR_CONF"

if [ "$1" == "--dev" ]; then
    echo "Checking frontend dependencies..."

    if ! (cd ../oioioi && pnpm list --depth=0 > /dev/null 2>&1); then
        echo "Dependencies mismatch or missing. Running pnpm install..."
        (cd ../oioioi && pnpm install)
    else
        echo "Dependencies are up to date."
    fi

    echo "Building frontend assets..."
    (cd ../oioioi && pnpm run build)

    echo "Applying migrations..."
    ./manage.py migrate 2>&1 | tee /sio2/deployment/logs/migrate.log
    echo "Migrations applied"
    ./manage.py loaddata ../oioioi/extra/dbdata/default_admin.json

    # Upload sandboxes to filetracker (s3dedup) on first run
    SANDBOX_MARKER="/sio2/deployment/media/.sandboxes_uploaded"
    if [ ! -f "$SANDBOX_MARKER" ]; then
        uploaded=
        for attempt in 1 2 3; do
            if ./manage.py upload_sandboxes_to_filetracker -d /sio2/sandboxes; then
                uploaded=1
                break
            fi

            if [ "$attempt" -lt 3 ]; then
                echo "Sandbox upload attempt $attempt failed, retrying in 10s..." >&2
                sleep 10
            fi
        done

        if [ -z "$uploaded" ]; then
            echo "Failed to upload sandboxes to filetracker" >&2
            exit 1
        fi

        touch "$SANDBOX_MARKER"
    else
        echo "Sandboxes already uploaded, skipping..."
    fi
fi

echo "Init Finished"

if ! (umask 077 && ./manage.py supervisor getconfig > "$SUPERVISOR_CONF"); then
    echo "Failed to generate Supervisor configuration" >&2
    exit 1
fi

exec ./manage.py supervisor --logfile=/sio2/deployment/logs/supervisor.log