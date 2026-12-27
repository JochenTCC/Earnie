#!/bin/bash
# preroot.sh — runs as ROOT before plugin folder replace (upgrade).

# Stopping removes the container. Remember its image, so the update in postroot.sh
# (earnie_ctl.sh pull) removes exactly this one.
ref=$(/usr/bin/docker inspect -f '{{.Config.Image}} {{.Image}}' earnie-productive 2>/dev/null || true)
case "$ref" in
  ghcr.io/jochentcc/earnie-energy:*)
    mkdir -p /var/lib/earnie && printf '%s\n' "${ref##* }" > /var/lib/earnie/last_image
    ;;
esac

systemctl stop earnie 2>/dev/null || true
exit 0
