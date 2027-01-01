#!/bin/sh
# titian-rpki.sh -- Linux read backend: BIRD RPKI protocol view.
# Read-only; delegates to titian-protocol.sh show-type RPKI.
SBIN_DIR=$(dirname "$0")
case "${1:-}" in
    show) exec "$SBIN_DIR/titian-protocol.sh" show-type RPKI ;;
    *) echo "Usage: $0 show" >&2; exit 2 ;;
esac
