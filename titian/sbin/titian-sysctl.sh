#!/bin/sh
# TITIAN — perintah `system sysctl` (kernel parameter, kedua OS).
# Bukan restorasi titian: tree lama TIDAK punya perintah sysctl sama
# sekali; ini fitur baru.
#
# Jalur persistensi (tanpa daemon/service baru):
#  1. running-config: perintah punya CONFIG di tree, jadi `save` +
#     replay startup-config menjalankannya lagi.
#  2. cermin OS-native (diterapkan otomatis saat boot oleh OS sendiri):
#       Debian: /etc/sysctl.d/99-titian.conf (systemd-sysctl)
#       FreeBSD: blok marker #-TITIAN-# ... #-ENDTITIAN-# di
#               /etc/sysctl.conf (rc sysctl). Baris di luar blok
#               tidak pernah disentuh.
#  Sumber cermin = state file $STATE_ROOT/sysctl.titian (bukan parsing
#  file OS). Nilai sebelum-set pertama dicatat di sysctl.titian.prev
#  agar `no system sysctl` bisa mengembalikan nilai live semula;
#  bila nilai awal tidak tercatat, nilai live bertahan sampai reboot
#  (cermin sudah bersih sehingga boot berikutnya memakai default).
#
# Validasi: key harus berbentuk MIB bertitik dan HARUS dikenali kernel
# yang sedang jalan (`sysctl -n key` sukses) — ini otomatis membedakan
# kunci Linux (net.ipv4.*) dari FreeBSD (net.inet.*). Nilai menolak
# karakter kontrol dan metakarakter shell (; | & ` $ < > \ " ') agar
# aman ditulis ke file cermin; vektor berspasi (mis. tcp_rmem
# "4096 87380 6291456") diizinkan — tulis pakai tanda kutip di CLI.
# POSIX sh (jalan di dash Debian dan sh FreeBSD).
set -u
OS=$(uname -s)
ROOT=${TITIAN_ROOT:-/opt/titian}
# Pager global: output show >1 layar lewat less (titian-page.sh).
# Prologue dipanggil SESUDAH setup warna/TTY bila ada, SEBELUM output pertama.
SBIN_DIR=$(dirname "$0")
. "$SBIN_DIR/titian-page.sh"
# Hanya subcommand baca yang dipager: set/generate/commit TIDAK —
# output-nya harus tetap streaming/langsung, bukan tertahan sampai EXIT.
case "${1:-}" in show) titian_page_begin ;; esac

STATE_ROOT=${TITIAN_STATE_ROOT:-/etc/titian}
STATE="$STATE_ROOT/sysctl.titian"
PREV="$STATE_ROOT/sysctl.titian.prev"

err() { echo "Error: $*" >&2; exit 33; }
warn() {
    if [ -t 2 ]; then printf '\033[33mWarning(sysctl):\033[0m %s\n' "$*" >&2
    else echo "Warning(sysctl): $*" >&2; fi
}

valid_key() {
    # MIB bertitik: segmen alfanumerik/underscore, minimal satu titik
    case "$1" in
        *.*)
            case "$1" in
                *[!A-Za-z0-9_.]*) return 1 ;;
                *..*|.*|*.) return 1 ;;
                *) return 0 ;;
            esac
            ;;
        *) return 1 ;;
    esac
}
valid_value() {
    # tolak kosong dan metakarakter shell (karakter kontrol praktis
    # tidak mungkin lewat baris perintah klish; nilai vektor berspasi
    # diizinkan)
    case "$1" in
        '') return 1 ;;
        *';'*|*'|'*|*'&'*|*'`'*|*'$'*|*'<'*|*'>'*|*'\'*|*'"'*|*"'"*) return 1 ;;
        *) return 0 ;;
    esac
}

state_set() {
    # $1=key $2=value: ganti baris key di state (tanpa duplikat)
    local esc
    mkdir -p "$ROOT/etc" 2>/dev/null || return 0
    touch "$STATE" 2>/dev/null || return 0
    esc=$(printf '%s' "$1" | sed 's/[.[\*^$]/\\&/g')
    grep -v "^$esc=" "$STATE" > "$STATE.tmp" 2>/dev/null; mv "$STATE.tmp" "$STATE" 2>/dev/null || true
    echo "$1=$2" >> "$STATE"
}
state_del() {
    local esc
    [ -f "$STATE" ] || return 0
    esc=$(printf '%s' "$1" | sed 's/[.[\*^$]/\\&/g')
    grep -v "^$esc=" "$STATE" > "$STATE.tmp" 2>/dev/null; mv "$STATE.tmp" "$STATE" 2>/dev/null || true
}
prev_get() {
    # format file: key=nilai-awal (nilai sysctl praktis tak mengandung '=')
    local esc
    [ -f "$PREV" ] || return 0
    esc=$(printf '%s' "$1" | sed 's/[.[\*^$]/\\&/g')
    grep "^$esc=" "$PREV" 2>/dev/null | tail -1 | cut -d= -f2-
}
prev_set() {
    # catat nilai awal hanya bila key belum pernah dicatat
    local cur esc
    [ -n "$(prev_get "$1")" ] && return 0
    cur=$(sysctl -n "$1" 2>/dev/null) || return 0
    mkdir -p "$ROOT/etc" 2>/dev/null || return 0
    touch "$PREV" 2>/dev/null || return 0
    esc=$(printf '%s' "$1" | sed 's/[.[\*^$]/\\&/g')
    grep -v "^$esc=" "$PREV" > "$PREV.tmp" 2>/dev/null; mv "$PREV.tmp" "$PREV" 2>/dev/null || true
    echo "$1=$cur" >> "$PREV"
}
prev_del() {
    local esc
    [ -f "$PREV" ] || return 0
    esc=$(printf '%s' "$1" | sed 's/[.[\*^$]/\\&/g')
    grep -v "^$esc=" "$PREV" > "$PREV.tmp" 2>/dev/null; mv "$PREV.tmp" "$PREV" 2>/dev/null || true
}

mirror_linux() {
    local f=/etc/sysctl.d/99-titian.conf
    mkdir -p /etc/sysctl.d 2>/dev/null || { warn "cannot mkdir /etc/sysctl.d"; return 0; }
    {
        echo "# TITIAN — managed by the command 'system sysctl'; do not edit manually"
        echo "# (applied when boot by systemd-sysctl; delete via 'no system sysctl <key>')"
        if [ -f "$STATE" ]; then
            # grep exit 1 bila state kosong (semua key dihapus) — itu
            # BUKAN gagal tulis; jangan biarkan statusnya menggagalkan mv
            grep -v '^$' "$STATE" 2>/dev/null || true
        fi
    } > "$f.tmp" 2>/dev/null && mv "$f.tmp" "$f" || { warn "failed to write $f"; return 0; }
}
mirror_freebsd() {
    local rc=/etc/sysctl.conf tmp
    tmp=$(mktemp /tmp/titian-sysctl.XXXXXX) || { warn "mktemp failed"; return 0; }
    {
        if [ -f "$rc" ]; then
            awk '/^#-TITIAN-#/{skip=1; next} /^#-ENDTITIAN-#/{skip=0; next} !skip {print}' "$rc"
        fi
        echo "#-TITIAN-#"
        if [ -f "$STATE" ]; then
            # lihat mirror_linux: grep exit 1 saat state kosong != gagal
            grep -v '^$' "$STATE" 2>/dev/null || true
        fi
        echo "#-ENDTITIAN-#"
    } > "$tmp" 2>/dev/null
    if [ -f "$rc" ]; then
        cp -f "$rc" /etc/sysctl.conf.titian-bak 2>/dev/null || true
    fi
    cat "$tmp" > "$rc" 2>/dev/null || { warn "failed to write $rc"; rm -f "$tmp"; return 0; }
    rm -f "$tmp"
}
mirror() { if [ "$OS" = "FreeBSD" ]; then mirror_freebsd; else mirror_linux; fi; }

sysctl_set() {
    # $1=key $2=value
    local key=$1 val=$2 cur
    valid_key "$key" || err "invalid sysctl key (must be MIB dotted, e.g. net.ipv4.ip_forward): $key"
    valid_value "$val" || err "value sysctl rejected (empty / contain character kontrol or metakarakter shell): $val"
    cur=$(sysctl -n "$key" 2>/dev/null) || err "key not recognized by this $OS kernel: $key (Linux net.ipv4.* keys do not exist on FreeBSD and vice versa)"
    prev_set "$key"
    if [ "$OS" = "FreeBSD" ]; then
        sysctl "$key=$val" >/dev/null 2>&1 || err "failed to set $key=$val (value in outside range allowed kernel?)"
    else
        sysctl -w "$key=$val" >/dev/null 2>&1 || err "failed to set $key=$val (value in outside range allowed kernel?)"
    fi
    state_set "$key" "$val"
    mirror
    echo "sysctl $key: $cur -> $val (live + persistent)"
}
sysctl_del() {
    # $1=key: hapus dari state+cermin; kembalikan nilai live semula bila tercatat
    local key=$1 prev
    valid_key "$key" || err "invalid sysctl key: $key"
    prev=$(prev_get "$key")
    state_del "$key"
    prev_del "$key"
    mirror
    if [ -n "$prev" ]; then
        if [ "$OS" = "FreeBSD" ]; then
            sysctl "$key=$prev" >/dev/null 2>&1 || warn "failed restore $key live to $prev"
        else
            sysctl -w "$key=$prev" >/dev/null 2>&1 || warn "failed restore $key live to $prev"
        fi
        echo "sysctl $key: deleted from mirror, value live restored to $prev"
    else
        echo "sysctl $key: deleted from mirror; live value persists until reboot (next boot uses the OS default)"
    fi
}

meaning() {
    # $1=key -> satu baris arti (kunci yang dikenal; sisanya "-")
    case "$1" in
        net.ipv4.ip_forward|net.inet.ip.forwarding) echo "router needs 1: kernel forwards packets between interfaces; 0 = plain host (endpoint)." ;;
        net.ipv6.conf.all.forwarding|net.inet6.ip6.forwarding) echo "like ip_forward, for IPv6." ;;
        net.ipv4.conf.all.rp_filter|net.ipv4.conf.default.rp_filter) echo "reverse-path filter: 1=strict (reject packets from unexpected paths — breaks asymmetric routing), 2=loose (recommended for routers), 0=off." ;;
        net.core.netdev_max_backlog) echo "incoming packet queue length before processing; increase on RX drops during bursts." ;;
        net.core.rmem_max|net.core.wmem_max) echo "maximum socket buffer an application may request (raising only this without tcp_rmem/tcp_wmem has no effect)." ;;
        net.ipv4.tcp_rmem|net.ipv4.tcp_wmem) echo "TCP buffer min/default/max (three numbers); raise max for high-throughput/high-latency sessions (long-distance BGP, large transfers)." ;;
        net.inet.tcp.sendbuf_max|net.inet.tcp.recvbuf_max) echo "maximum FreeBSD TCP buffer; raise for high-throughput/high-latency sessions." ;;
        net.ipv4.tcp_congestion_control) echo "TCP congestion control algorithm (cubic/bbr if available)." ;;
        *) echo "-" ;;
    esac
}
sysctl_show() {
    echo "Sysctl managed by Titian ($OS) — current live values:"
    if [ ! -s "$STATE" ]; then
        echo "  (none yet — use 'system sysctl <key> <value>' for menambah)"
        return 0
    fi
    while IFS='=' read -r k v; do
        [ -n "$k" ] || continue
        live=$(sysctl -n "$k" 2>/dev/null || echo "?")
        echo "  $k = $live (saved: $v)"
        echo "    meaning: $(meaning "$k")"
    done < "$STATE"
}
sysctl_apply() {
    # terapkan ulang semua baris state (perbaikan manual; boot OS
    # sudah menerapkan cermin sendiri sehingga tidak di-hook ke boot)
    [ -f "$STATE" ] || return 0
    while IFS='=' read -r k v; do
        [ -n "$k" ] || continue
        if [ "$OS" = "FreeBSD" ]; then
            sysctl "$k=$v" >/dev/null 2>&1 || true
        else
            sysctl -w "$k=$v" >/dev/null 2>&1 || true
        fi
    done < "$STATE"
}

case "${1:-}" in
    set) sysctl_set "$2" "$3" ;;
    del) sysctl_del "$2" ;;
    show) sysctl_show ;;
    apply) sysctl_apply ;;
    mirror) mirror ;;
    *) echo "Usage: $0 {set|del|show|apply|mirror} ..." >&2; exit 2 ;;
esac
