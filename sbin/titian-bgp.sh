#!/bin/sh
# titian-bgp.sh -- Linux read backend: BIRD BGP protocol view.
# Read-only; delegates to titian-protocol.sh show-type BGP.
SBIN_DIR=$(dirname "$0")
case "${1:-}" in
    show) exec "$SBIN_DIR/titian-protocol.sh" show-type BGP ;;
    *) echo "Usage: $0 show" >&2; exit 2 ;;
esac
