#!/bin/sh
# titian-direct.sh -- Linux read backend: BIRD Direct protocol view.
# Read-only; delegates to titian-protocol.sh show-type Direct.
SBIN_DIR=$(dirname "$0")
case "${1:-}" in
    show) exec "$SBIN_DIR/titian-protocol.sh" show-type Direct ;;
    *) echo "Usage: $0 show" >&2; exit 2 ;;
esac
