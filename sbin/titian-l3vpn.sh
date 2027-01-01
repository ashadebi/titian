#!/bin/sh
# titian-l3vpn.sh -- Linux read backend: BIRD L3VPN protocol view.
# Read-only; delegates to titian-protocol.sh show-type L3VPN.
SBIN_DIR=$(dirname "$0")
case "${1:-}" in
    show) exec "$SBIN_DIR/titian-protocol.sh" show-type L3VPN ;;
    *) echo "Usage: $0 show" >&2; exit 2 ;;
esac
