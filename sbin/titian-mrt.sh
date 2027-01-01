#!/bin/sh
# titian-mrt.sh -- Linux read backend: BIRD MRT protocol view.
# Read-only; delegates to titian-protocol.sh show-type MRT.
SBIN_DIR=$(dirname "$0")
case "${1:-}" in
    show) exec "$SBIN_DIR/titian-protocol.sh" show-type MRT ;;
    *) echo "Usage: $0 show" >&2; exit 2 ;;
esac
