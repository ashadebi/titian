#!/bin/sh
# titian-protocol.sh -- Linux read backend for BIRD protocol views.
# Read-only: wraps titian-birdc.sh show-protocols (same backend family
# as the CLI show commands) and filters by protocol type. A protocol
# type that is not configured is an empty-but-valid answer, not an
# error; BIRD down is passed through as the birdc wrapper marker.
# Usage: show | show-type <Proto>   (Proto = BGP, OSPF, ...)
SBIN_DIR=$(dirname "$0")
BIRDC="$SBIN_DIR/titian-birdc.sh"

show_type() {
    _proto=$1
    _out=$("$BIRDC" show-protocols 2>&1)
    case "$_out" in
        *"(birdc tidak ada"*|*"(BIRD tidak jalan"*)
            printf '%s\n' "$_out"; return 0 ;;
    esac
    # Header + rows whose Proto column (field 2) matches.
    printf '%s\n' "$_out" | awk -v p="$_proto" '
        NR==1 { print; next }
        $2==p { print; found=1 }
        END { if (!found) printf "(no %s protocol configured)\n", p }'
    # Definition lines only (never the whole config body, so no
    # credential material can leak through this view).
    _lower=$(printf '%s' "$_proto" | tr 'A-Z' 'a-z')
    for _f in /opt/titian/etc/bird.d/*.conf /etc/bird/bird.conf; do
        [ -f "$_f" ] || continue
        grep -hE "^[[:space:]]*protocol[[:space:]]+$_lower([[:space:]]|\{)" "$_f" 2>/dev/null |
            sed 's/^/config: /'
    done
    return 0
}

case "${1:-}" in
    show)
        # Device + Kernel share this backend (API /device and /kernel).
        show_type Device
        show_type Kernel
        ;;
    show-type)
        [ -n "${2:-}" ] || { echo "Usage: $0 show-type <Proto>" >&2; exit 2; }
        show_type "$2"
        ;;
    *) echo "Usage: $0 {show|show-type <Proto>}" >&2; exit 2 ;;
esac
