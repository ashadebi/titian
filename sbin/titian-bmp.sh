#!/bin/sh
# titian-bmp.sh -- Linux read backend: BIRD BMP protocol view.
# Read-only; delegates to titian-protocol.sh show-type BMP.
SBIN_DIR=$(dirname "$0")
case "${1:-}" in
    show) exec "$SBIN_DIR/titian-protocol.sh" show-type BMP ;;
    *) echo "Usage: $0 show" >&2; exit 2 ;;
esac
