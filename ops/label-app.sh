#!/usr/bin/env bash
# The phone labelling page (Phase 4, task 4.3): `scout label` as a marimo app on the box,
# opened from a phone on the home Wi-Fi. Run it as shaw2012 from /srv/scout/code:
#
#   ops/label-app.sh start    build the image if the code changed, start it, print the address
#   ops/label-app.sh stop     stop and remove it (labels are already saved)
#   ops/label-app.sh status   is it running, and its address
#
# The first start makes the page's password in ${SCOUT_HOME}/secrets/label-app.env (mode 600).
# The address it prints carries the password, so a bookmark (or "Add to Home Screen") logs you
# straight in. To change the password: delete that file, then stop and start.

set -euo pipefail

SCOUT_HOME=${SCOUT_HOME:-/srv/scout}
PORT=${SCOUT_LABEL_APP_PORT:-2718}
SECRET="$SCOUT_HOME/secrets/label-app.env"

cd "$(dirname "$0")/.."

dc() { docker compose --profile scout --profile label "$@"; }

ensure_secret() {
    if [ ! -s "$SECRET" ]; then
        local pw
        pw=$(od -An -N15 -tx1 /dev/urandom | tr -d ' \n')
        (umask 077 && printf 'LABEL_APP_PASSWORD=%s\n' "$pw" >"$SECRET")
        echo "Made the page's password: $SECRET"
    fi
}

box_ip() {
    local ip
    ip=$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i = 1; i < NF; i++) if ($i == "src") print $(i + 1)}')
    [ -n "$ip" ] || ip=$(hostname -I | awk '{print $1}')
    echo "$ip"
}

address() {
    local pw
    pw=$(sed -n 's/^LABEL_APP_PASSWORD=//p' "$SECRET")
    echo "On your phone (home Wi-Fi), open:"
    echo "  http://$(box_ip):$PORT/?access_token=$pw"
}

wait_up() {
    command -v curl >/dev/null || return 0
    for _ in $(seq 1 30); do
        if curl -s -o /dev/null --max-time 2 "http://127.0.0.1:$PORT/"; then
            return 0
        fi
        sleep 1
    done
    echo "The page didn't answer within 30 s. Its log: docker compose --profile label logs label-app"
    return 1
}

case "${1:-}" in
start)
    ensure_secret
    dc build label-app
    dc up -d --no-deps label-app   # never touches the db container
    wait_up
    address
    echo "Stop it when you're done: ops/label-app.sh stop"
    ;;
stop)
    dc rm -sf label-app
    ;;
status)
    dc ps label-app
    if [ -s "$SECRET" ]; then address; fi
    ;;
*)
    echo "usage: ops/label-app.sh start | stop | status" >&2
    exit 2
    ;;
esac
