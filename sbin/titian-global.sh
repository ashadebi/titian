#!/bin/sh
# titian-global.sh -- Linux read backend: BIRD global status + tables.
# show-tables prints "<nettype> <name>" per routing table, derived
# from birdc show symbols (lines "<name> routing table").
SBIN_DIR=$(dirname "$0")
case "${1:-}" in
    show)
        "$SBIN_DIR/titian-birdc.sh" show-status
        echo "-- protocols:"
        "$SBIN_DIR/titian-birdc.sh" show-protocols
        ;;
    show-tables)
        _out=$("$SBIN_DIR/titian-birdc.sh" show-symbols 2>&1)
        case "$_out" in
            *"(birdc tidak ada"*|*"(BIRD tidak jalan"*)
                printf '%s\n' "$_out"; exit 0 ;;
        esac
        printf '%s\n' "$_out" | awk '
            /routing table/ {
                name=$1
                if (name ~ /6$/) net="ipv6"
                else if (name ~ /4$/) net="ipv4"
                else net="table"
                print net, name
            }'
        ;;
    *) echo "Usage: $0 {show|show-tables}" >&2; exit 2 ;;
esac
