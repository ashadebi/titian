#!/bin/sh
# TITIAN — kelola redistribusi route ke peer BGP lewat CLI (bird-view).
#   redistribute static enable|disable : ekspor route RTS_STATIC ke BGP
#     (toggle via guard line di bgp_export_attr; isi cabang dipertahankan)
#   redistribute direct enable|disable : protokol direct + cabang RTS_DEVICE
#     (route connected interface -> BGP)
#   redistribute show : status static/direct + cabang export terkait
# Pola: edit section -> generate check (parse saja) -> lolos baru generate.
# POSIX sh. Dipanggil dari bird-view sebagai ${RT_SBIN}/titian-redist.sh.
DIR=$(dirname "$0")
ROOT=$(dirname "$DIR")
STATE_ROOT=${TITIAN_STATE_ROOT:-/etc/titian}
FILTER="$STATE_ROOT/bird.d/filter.conf"
DIRECT="$STATE_ROOT/bird.d/direct.conf"
BIRD_SH="$DIR/titian-bird.sh"
err() { echo "Error: $*" >&2; exit 33; }
[ -f "$FILTER" ] || err "filter.conf does not exist: $FILTER"
[ -x "$BIRD_SH" ] || err "titian-bird.sh does not exist: $BIRD_SH"

# apply SECTION: check dulu, lolos baru generate; gagal -> tidak terap.
apply() {
    if ! "$BIRD_SH" check "$1" >/tmp/titian-redist-check.out 2>&1; then
        cat /tmp/titian-redist-check.out >&2
        err "parse failed section $1 (no changes applied)"
    fi
    "$BIRD_SH" generate "$1" || err "generate $1 failed after check passes"
}

# --- static: guard line di ATAS bgp_export_attr (blokir SEMUA cabang static,
# termasuk cabang net-spesifik seperti /25 yang dievaluasi sebelum cabang
# RTS_STATIC; guard lokal-cabang tidak cukup) ---
GUARD="    if source = RTS_STATIC then reject;"
static_state() {
    if grep -qF -- "$GUARD" "$FILTER"; then echo "disabled"; else echo "enabled"; fi
}
static_enable() {
    if [ "$(static_state)" = "enabled" ]; then echo "static export already active"; return 0; fi
    awk -v g="$GUARD" '
        /^filter bgp_export_attr/ { infilter = 1 }
        infilter && $0 == g { next }
        { print }
    ' "$FILTER" > "$FILTER.tmp" || err "failed to edit $FILTER"
    mv "$FILTER.tmp" "$FILTER" || err "failed to write $FILTER"
    apply filter
    echo "static export: enabled"
}
static_disable() {
    if [ "$(static_state)" = "disabled" ]; then echo "static export already inactive"; return 0; fi
    awk -v g="$GUARD" '
        /^filter bgp_export_attr/ { infilter = 1; print; print g; inserted = 1; next }
        { print }
        END { if (!infilter || !inserted) exit 3 }
    ' "$FILTER" > "$FILTER.tmp"; rc=$?
    case $rc in
        3) rm -f "$FILTER.tmp"; err "filter bgp_export_attr not found in $FILTER" ;;
        0) mv "$FILTER.tmp" "$FILTER" || err "failed to write $FILTER"; apply filter; echo "static export: disabled" ;;
        *) rm -f "$FILTER.tmp"; err "failed to edit $FILTER" ;;
    esac
}

# --- direct: protocol direct + cabang RTS_DEVICE di bgp_export_attr ---
DEVBR="    if source = RTS_DEVICE then accept;"
direct_state() {
    if grep -q "protocol direct" "$DIRECT" 2>/dev/null && grep -qF -- "$DEVBR" "$FILTER"; then echo "enabled"; else echo "disabled"; fi
}
direct_enable() {
    if [ "$(direct_state)" = "enabled" ]; then echo "direct export already active"; return 0; fi
    # 1) cabang RTS_DEVICE di filter (sisip sebelum reject akhir bgp_export_attr)
    if ! grep -qF -- "$DEVBR" "$FILTER"; then
        awk -v b="$DEVBR" '
            /^filter bgp_export_attr/ { infilter = 1 }
            infilter && !inserted && /^ *reject;$/ { print b; inserted = 1 }
            { print }
            END { if (!infilter || !inserted) exit 3 }
        ' "$FILTER" > "$FILTER.tmp"; rc=$?
        case $rc in
            3) rm -f "$FILTER.tmp"; err "filter bgp_export_attr not found in $FILTER" ;;
            0) mv "$FILTER.tmp" "$FILTER" || err "failed to write $FILTER" ;;
            *) rm -f "$FILTER.tmp"; err "failed to edit $FILTER" ;;
        esac
        apply filter
    fi
    # 2) protokol direct (interface PtP lab; default per-OS bila tanpa argumen)
    # B4: didaftarkan ke intent direct (titian-direct.sh) lalu generate —
    # JANGAN tulis bird.d/direct.conf langsung: commit (apply_direct)
    # me-render ulang section dari intent, tulisan langsung akan tertimpa.
    if [ -n "$1" ]; then iface=$1; elif [ "$(uname -s)" = "FreeBSD" ]; then iface=vtnet1; else iface=enp9s0; fi
    sh "$DIR/titian-direct.sh" interface-add "$iface" || err "failed record interface direct $iface"
    apply direct
    echo "direct export: enabled (interface $iface)"
}
direct_disable() {
    if [ "$(direct_state)" = "disabled" ]; then echo "direct export already inactive"; return 0; fi
    awk -v b="$DEVBR" '
        $0 == b { next }
        { print }
    ' "$FILTER" > "$FILTER.tmp" || err "failed to edit $FILTER"
    mv "$FILTER.tmp" "$FILTER" || err "failed to write $FILTER"
    apply filter
    # B4: kosongkan intent direct dulu — generate berikut menulis section
    # comment-only (protocol direct tidak dibuat).
    sh "$DIR/titian-direct.sh" clear || err "failed empty intent direct"
    printf '# TITIAN bird.d/direct.conf — protocol direct inactive.\n' > "$DIRECT" || err "failed to write $DIRECT"
    apply direct
    echo "direct export: disabled"
}

redist_show() {
    echo "static export: $(static_state)"
    echo "direct export: $(direct_state)"
    echo "--- branch export (filter) ---"
    grep -E "RTS_STATIC|RTS_DEVICE" "$FILTER" || echo "(no RTS_* branches)"
    echo "--- direct.conf ---"
    cat "$DIRECT" 2>/dev/null || echo "(no direct.conf)"
}

case "${1:-}" in
    static-enable)  static_enable ;;
    static-disable) static_disable ;;
    direct-enable)  direct_enable "$2" ;;
    direct-disable) direct_disable ;;
    show)           redist_show ;;
    *) echo "Usage: $0 {static-enable|static-disable|direct-enable [iface]|direct-disable|show}" >&2; exit 2 ;;
esac
