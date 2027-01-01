#!/bin/sh
# titian-static.sh -- Linux read backend: static routes.
# Sources: kernel routes with proto static (ip route) + BIRD Static
# protocol instances. Empty-but-valid when neither exists.
SBIN_DIR=$(dirname "$0")
case "${1:-}" in
    show)
        echo "-- kernel static routes (ip route show proto static):"
        _r4=$(ip -4 route show proto static 2>/dev/null)
        _r6=$(ip -6 route show proto static 2>/dev/null)
        if [ -n "$_r4$_r6" ]; then
            [ -n "$_r4" ] && printf '%s\n' "$_r4"
            [ -n "$_r6" ] && printf '%s\n' "$_r6"
        else
            echo "(no static routes in kernel)"
        fi
        echo "-- BIRD Static protocol:"
        "$SBIN_DIR/titian-protocol.sh" show-type Static
        ;;
    *) echo "Usage: $0 show" >&2; exit 2 ;;
esac
