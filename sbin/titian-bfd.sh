#!/bin/sh
# titian-bfd.sh -- Linux read backend: BIRD BFD protocol + sessions.
SBIN_DIR=$(dirname "$0")
case "${1:-}" in
    show) exec "$SBIN_DIR/titian-protocol.sh" show-type BFD ;;
    show-sessions) exec "$SBIN_DIR/titian-birdc.sh" show-bfd-sessions ;;
    *) echo "Usage: $0 {show|show-sessions}" >&2; exit 2 ;;
esac
