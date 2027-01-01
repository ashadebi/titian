#!/bin/sh
# titian-ospf.sh -- Linux read backend: BIRD OSPF protocol view.
# Read-only; delegates to titian-protocol.sh show-type OSPF.
SBIN_DIR=$(dirname "$0")
case "${1:-}" in
    show) exec "$SBIN_DIR/titian-protocol.sh" show-type OSPF ;;
    *) echo "Usage: $0 show" >&2; exit 2 ;;
esac
