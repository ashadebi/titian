#!/bin/sh
# titian-pipe.sh -- Linux read backend: BIRD Pipe protocol view.
# Read-only; delegates to titian-protocol.sh show-type Pipe.
SBIN_DIR=$(dirname "$0")
case "${1:-}" in
    show) exec "$SBIN_DIR/titian-protocol.sh" show-type Pipe ;;
    *) echo "Usage: $0 show" >&2; exit 2 ;;
esac
