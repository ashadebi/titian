#!/bin/sh
# titian-show-config.sh — baca startup-config / running-config (read-only).
# Dipakai API: GET /api/v1/config/startup (dan /running via checkpoint).
# Dibuat 10 Des 2026 (port Linux) — script ini TIDAK ADA di branch
# titian-api, sehingga endpoint /api/v1/config/startup rusak di BSDRP
# (backend tidak ditemukan). Di main script ini ada di kedua OS.
# POSIX sh.
ROOT=${TITIAN_ROOT:-/opt/titian}
SBIN_DIR=$(dirname "$0")
err() { echo "Error: $*" >&2; exit 33; }

cmd_startup() {
    # $1 = "no-more" (diterima, diabaikan — output selalu dump penuh;
    # API yang mem-paging). Cetak isi startup-config apa adanya.
    _f="$ROOT/etc/startup-config"
    [ -f "$_f" ] || err "startup-config does not exist — run 'save' first"
    cat "$_f"
}

cmd_running() {
    # Dump live via checkpoint (konf dump -> batch clish show
    # running-config -> fallback startup-config), lalu cetak.
    _tmp=$(mktemp /tmp/titian-show-run.XXXXXX) || err "mktemp failed"
    if ! "$SBIN_DIR/titian-checkpoint.sh" dump-running "$_tmp" >/dev/null 2>&1; then
        rm -f "$_tmp"
        err "dump running-config gagal (live + fallback startup-config)"
    fi
    cat "$_tmp"
    rm -f "$_tmp"
}

case "${1:-}" in
    startup) cmd_startup "${2:-}" ;;
    running) cmd_running "${2:-}" ;;
    *) echo "Usage: $0 {startup|running} [no-more]" >&2; exit 2 ;;
esac
exit 0
