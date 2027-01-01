#!/usr/bin/env bash
# Bambu-Run convenience wrapper
# Usage: ./native/bambu-run.sh {start|stop|restart|status|logs|update}
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VENV_DIR="$REPO_DIR/.venv"
MANAGE="$VENV_DIR/bin/python $REPO_DIR/standalone/manage.py"
SERVICES="bambu-run-web.service bambu-run-collector.service"

# Before 0.3.0, MCP was a service of its own that let everybody in. Now it is part of the web service.
OLD_MCP="$HOME/.config/systemd/user/bambu-run-mcp.service"
if [ -f "$OLD_MCP" ]; then
    echo "Removing the old MCP service. Turn MCP on again on the Settings page."
    systemctl --user disable --now bambu-run-mcp.service || true
    rm "$OLD_MCP"
    systemctl --user daemon-reload
fi

case "${1:-help}" in
    start)
        systemctl --user start $SERVICES
        echo "Bambu-Run started."
        ;;
    stop)
        systemctl --user stop $SERVICES
        echo "Bambu-Run stopped."
        ;;
    restart)
        systemctl --user restart $SERVICES
        echo "Bambu-Run restarted."
        ;;
    status)
        systemctl --user status $SERVICES --no-pager
        ;;
    logs)
        journalctl --user -u bambu-run-web -u bambu-run-collector -f --no-hostname
        ;;
    update)
        echo "Pulling latest code..."
        cd "$REPO_DIR" && git pull

        echo "Installing dependencies..."
        "$VENV_DIR/bin/pip" install --quiet ".[standalone]"

        echo "Running migrations..."
        $MANAGE migrate --noinput

        echo "Updating the filament color catalog..."
        $MANAGE bambu_import_colors "$REPO_DIR/docs/Bambu_Color_Catalog/"

        echo "Collecting static files..."
        $MANAGE collectstatic --noinput --clear 2>/dev/null

        echo "Restarting services..."
        systemctl --user restart $SERVICES

        echo "Update complete."
        ;;
    help|*)
        echo "Usage: $0 {start|stop|restart|status|logs|update}"
        echo
        echo "  start    Start web + collector services"
        echo "  stop     Stop web + collector services"
        echo "  restart  Restart web + collector services"
        echo "  status   Show service status"
        echo "  logs     Tail live logs (Ctrl+C to stop)"
        echo "  update   Pull latest code, install deps, migrate, restart"
        ;;
esac
