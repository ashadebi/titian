#!/bin/sh
# titian-radv.sh -- Linux read backend: BIRD Radv protocol view.
# Read-only; delegates to titian-protocol.sh show-type Radv.
SBIN_DIR=$(dirname "$0")
case "${1:-}" in
    show) exec "$SBIN_DIR/titian-protocol.sh" show-type Radv ;;
    *) echo "Usage: $0 show" >&2; exit 2 ;;
esac
