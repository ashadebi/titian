#!/bin/sh
# titian-rip.sh -- Linux read backend: BIRD RIP protocol view.
# Read-only; delegates to titian-protocol.sh show-type RIP.
SBIN_DIR=$(dirname "$0")
case "${1:-}" in
    show) exec "$SBIN_DIR/titian-protocol.sh" show-type RIP ;;
    *) echo "Usage: $0 show" >&2; exit 2 ;;
esac
