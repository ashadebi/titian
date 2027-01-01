#!/bin/sh
# titian-aggregator.sh -- Linux read backend: BIRD Aggregator protocol view.
# Read-only; delegates to titian-protocol.sh show-type Aggregator.
SBIN_DIR=$(dirname "$0")
case "${1:-}" in
    show) exec "$SBIN_DIR/titian-protocol.sh" show-type Aggregator ;;
    *) echo "Usage: $0 show" >&2; exit 2 ;;
esac
