#!/usr/bin/env bash
# Convenience wrapper around the persistent HMS systemd user service.
set -euo pipefail

SERVICE="hms.service"
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${PORT:-5000}"

usage() {
  cat <<EOF
Usage: ./hms.sh <command>

Commands:
  start      Start the HMS web service
  stop       Stop the HMS web service
  restart    Restart the HMS web service
  status     Show service status
  logs       Follow live application logs
  reset      Reset the SQLite database (drop + recreate + seed), then restart
  url        Print local and LAN URLs

The service is installed as a systemd --user unit and starts on login/boot.
EOF
}

case "${1:-}" in
  start)   systemctl --user start "$SERVICE"; systemctl --user is-active "$SERVICE" ;;
  stop)    systemctl --user stop "$SERVICE" ;;
  restart) systemctl --user restart "$SERVICE"; systemctl --user is-active "$SERVICE" ;;
  status)  systemctl --user status "$SERVICE" --no-pager ;;
  logs)    tail -n 50 -f "$APP_DIR/logs/error.log" ;;
  reset)
    cd "$APP_DIR"
    .venv/bin/python manage.py reset-db
    systemctl --user restart "$SERVICE"
    sleep 2
    curl -s -o /dev/null -w "HMS restarted: HTTP %{http_code}\n" "http://127.0.0.1:${PORT}/auth/login"
    ;;
  url)
    echo "Local: http://127.0.0.1:${PORT}"
    for ip in $(ip -4 addr show scope global 2>/dev/null | awk '/inet /{print $2}' | cut -d/ -f1 | grep -Ev '^172\.(1[7-9]|2[0-9])\.'); do
      echo "LAN:   http://${ip}:${PORT}"
    done
    ;;
  *) usage; exit 1 ;;
esac
