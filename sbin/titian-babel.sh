#!/bin/sh
# titian-babel.sh -- Linux read backend: BIRD Babel protocol view.
# Read-only; delegates to titian-protocol.sh show-type Babel.
SBIN_DIR=$(dirname "$0")
case "${1:-}" in
    show) exec "$SBIN_DIR/titian-protocol.sh" show-type Babel ;;
    *) echo "Usage: $0 show" >&2; exit 2 ;;
esac
