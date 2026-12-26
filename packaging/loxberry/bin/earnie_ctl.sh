#!/bin/bash
# earnie_ctl.sh — passwordless sudo via plugin sudoers + bin/ for Plugin Admin UI.
# Usage: earnie_ctl.sh start|stop|restart|status|pull|auto-pull
# Installed to REPLACELBPBINDIR (LoxBerry only installs plugin bin/, not sbin/).

set -u

ACTION="${1:-}"
SERVICE="earnie"
COMPOSE_DIR="REPLACELBPDATADIR/docker"
PLUGIN_ENV="REPLACELBPCONFIGDIR/plugin.env"
CONTAINER="earnie-productive"
IMAGE_REPO="ghcr.io/jochentcc/earnie-energy"

env_val() {
  local key="$1"
  local val=""
  if [ -f "$PLUGIN_ENV" ]; then
    val=$(grep -E "^${key}=" "$PLUGIN_ENV" | tail -1 | cut -d= -f2- | tr -d '[:space:]')
  fi
  printf '%s' "$val"
}

running_image() {
  # Image id of the Earnie container; empty without a container or when it runs another repository.
  local ref
  ref=$(/usr/bin/docker inspect -f '{{.Config.Image}} {{.Image}}' "$CONTAINER" 2>/dev/null) || return 0
  case "$ref" in
    "$IMAGE_REPO":*) printf '%s' "${ref##* }" ;;
  esac
}

configured_image() {
  # Local image id of the configured tag (used when the service is stopped: no container then).
  local tag=""
  if [ -f "$COMPOSE_DIR/.env" ]; then
    tag=$(grep -E '^EARNIE_IMAGE_TAG=' "$COMPOSE_DIR/.env" | tail -1 | cut -d= -f2- | tr -d '[:space:]')
  fi
  /usr/bin/docker image inspect -f '{{.Id}}' "$IMAGE_REPO:${tag:-latest}" 2>/dev/null || true
}

remove_replaced_image() {
  # Only the image Earnie ran before this update, never another one. No --force: Docker
  # refuses when another container or tag still uses it.
  local old="$1" new
  new="$(running_image)"
  if [ -z "$old" ] || [ -z "$new" ] || [ "$old" = "$new" ]; then
    return 0
  fi
  if /usr/bin/docker image rm "$old" >/dev/null; then
    echo "Removed the replaced Earnie image $old"
  else
    echo "Replaced Earnie image $old kept (still in use or tagged)" >&2
  fi
}

do_pull() {
  local old_image
  if [ -d "$COMPOSE_DIR" ]; then
    # Refresh compose .env from plugin.env before pull (tag may have changed).
    SYNC="$COMPOSE_DIR/sync_compose_env.sh"
    if [ -f "$SYNC" ] && [ -f "$PLUGIN_ENV" ]; then
      bash "$SYNC" "$PLUGIN_ENV" "$COMPOSE_DIR" || true
    fi
    cd "$COMPOSE_DIR" || exit 1
    old_image="$(running_image)"
    if [ -z "$old_image" ]; then
      old_image="$(configured_image)"
    fi
    /usr/bin/docker compose pull
    # Replaces the container only when the image or the compose file changed.
    if /usr/bin/docker compose up -d --remove-orphans; then
      remove_replaced_image "$old_image"
    fi
  fi
}

case "$ACTION" in
  start)
    systemctl start "$SERVICE"
    ;;
  stop)
    systemctl stop "$SERVICE"
    ;;
  restart)
    systemctl restart "$SERVICE"
    ;;
  pull)
    do_pull
    systemctl restart "$SERVICE"
    ;;
  auto-pull)
    # Daily timer: only stable/prerelease with EARNIE_AUTO_UPDATE=1. Never for pinned.
    CHANNEL="$(env_val EARNIE_CHANNEL)"
    if [ -z "$CHANNEL" ]; then
      CHANNEL="stable"
    fi
    AUTO="$(env_val EARNIE_AUTO_UPDATE)"
    if [ -z "$AUTO" ]; then
      AUTO="1"
    fi
    case "$CHANNEL" in
      stable|prerelease)
        case "$AUTO" in
          1|true|yes|on)
            do_pull
            ;;
          *)
            echo "auto-pull skipped: EARNIE_AUTO_UPDATE=$AUTO" >&2
            ;;
        esac
        ;;
      *)
        echo "auto-pull skipped: channel=$CHANNEL" >&2
        ;;
    esac
    ;;
  status)
    systemctl show --value --property ActiveState "$SERVICE" 2>/dev/null || echo "unknown"
    docker inspect -f '{{.State.Status}}' "$CONTAINER" 2>/dev/null || true
    ;;
  *)
    echo "Usage: $0 start|stop|restart|status|pull|auto-pull" >&2
    exit 1
    ;;
esac

exit 0
