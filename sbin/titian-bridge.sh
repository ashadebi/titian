#!/bin/sh
# titian-bridge.sh — backend bridge L2 (FreeBSD if_bridge) untuk Titian.
# Memetakan layanan L2: bridge menggabungkan interface L2 (vxlan,
# vlan, ethernet, lagg) ke satu segmen broadcast. Pola utama: VXLAN
# overlay dijembatani ke VLAN / interface lokal.
#
# Usage: titian-bridge.sh create <bridge> | destroy <bridge>
#        titian-bridge.sh add-member <bridge> <iface>
#        titian-bridge.sh del-member <bridge> <iface>
#        titian-bridge.sh show [bridge]
#
# POSIX sh, no bashisms. FreeBSD 16 (if_bridge) + Linux (ip/sysfs).
# PORT LINUX (Debian, main, 10 Des 2026): `show` diimplementasi native
# Linux (ip + /sys/class/net/<br>/brif) dengan format keluaran yang SAMA
# dengan FreeBSD (blok `== nama ==`, flags/ether/inet/member:) supaya
# parser API tidak berubah. create/destroy/add-member/del-member masih
# FreeBSD saja (bridge Linux dikelola accel-ppp/networkd, bukan script ini).
#
# BSDRP_klish, dibuat 2026-11-12 (fitur bridge atas perintah user).

PROG="titian-bridge"
OS=$(uname -s 2>/dev/null || echo FreeBSD)

err() { echo "Error: $*" >&2; exit 33; }
# Pager global: output show >1 layar lewat less (titian-page.sh).
# Prologue dipanggil SESUDAH setup warna/TTY bila ada, SEBELUM output pertama.
SBIN_DIR=$(dirname "$0")
. "$SBIN_DIR/titian-page.sh"
# Hanya subcommand baca yang dipager: set/generate/commit TIDAK —
# output-nya harus tetap streaming/langsung, bukan tertahan sampai EXIT.
case "${1:-}" in show) titian_page_begin ;; esac

warn() { echo "Warning: $*" >&2; }

iface_exists() {
    ifconfig "$1" >/dev/null 2>&1
}

# --- create: buat bridge + tandai managed + persistenkan modul ---
cmd_create() {
    _br="$1"
    case "$_br" in
        bridge[0-9]*|bridge[0-9]) : ;;
        *) err "nama bridge harus bridge[N] (contoh bridge0)" ;;
    esac
    if [ "$OS" = "FreeBSD" ]; then
        kldload if_bridge 2>/dev/null || true
        if ! grep -qx 'if_bridge_load="YES"' /boot/loader.conf 2>/dev/null; then
            echo 'if_bridge_load="YES"' >> /boot/loader.conf 2>/dev/null || \
                warn "gagal tulis /boot/loader.conf (modul if_bridge tidak persisten reboot)"
        fi
        if ! iface_exists "$_br"; then
            ifconfig "$_br" create || err "gagal create $_br"
        fi
        ifconfig "$_br" up 2>/dev/null || true
    else
        err "bridge belum didukung di $OS (baru FreeBSD)"
    fi
    # Tandai managed agar ikut persist + startup-config.
    if [ -x "${RT_SBIN:-/opt/titian/sbin}/titian-persist.sh" ]; then
        "${RT_SBIN:-/opt/titian/sbin}/titian-persist.sh" mark-if "$_br" 2>/dev/null || true
    fi
    echo "bridge $_br dibuat"
    exit 0
}

# --- destroy: hapus bridge ---
cmd_destroy() {
    _br="$1"
    if iface_exists "$_br"; then
        ifconfig "$_br" destroy 2>/dev/null || err "gagal destroy $_br (masih ada anggota? lepas dulu)"
    else
        echo "$_br not found (already hilang)"
        exit 0
    fi
    if [ -x "${RT_SBIN:-/opt/titian/sbin}/titian-persist.sh" ]; then
        "${RT_SBIN:-/opt/titian/sbin}/titian-persist.sh" drop-if "$_br" 2>/dev/null || true
    fi
    echo "bridge $_br deleted"
    exit 0
}

# --- add-member: gabung interface ke bridge ---
cmd_add_member() {
    _br="$1"; _if="$2"
    iface_exists "$_br" || err "bridge $_br tidak ada (buat dulu: interface bridge $_br)"
    iface_exists "$_if" || err "interface $_if tidak ditemukan di sistem (lihat 'show interfaces')"
    if [ "$_br" = "$_if" ]; then
        err "bridge tidak bisa menjadi anggota dirinya sendiri"
    fi
    # Anggota harus UP agar bridge meneruskan trafik.
    ifconfig "$_if" up 2>/dev/null || true
    if ! ifconfig "$_br" addm "$_if" 2>/dev/null; then
        # Sudah anggota? cek.
        if ifconfig "$_br" 2>/dev/null | grep -q "member: $_if"; then
            echo "$_if already anggota $_br"
            exit 0
        fi
        err "gagal tambah $_if ke $_br"
    fi
    echo "$_if added to $_br"
    exit 0
}

# --- del-member: lepas interface dari bridge ---
cmd_del_member() {
    _br="$1"; _if="$2"
    if ! iface_exists "$_br"; then
        echo "bridge $_br no  (already hilang)"
        exit 0
    fi
    if ! ifconfig "$_br" deletem "$_if" 2>/dev/null; then
        if ! ifconfig "$_br" 2>/dev/null | grep -q "member: $_if"; then
            echo "$_if not anggota $_br"
            exit 0
        fi
        err "gagal lepas $_if dari $_br"
    fi
    echo "$_if dilepas from $_br"
    exit 0
}

# --- show: tampilkan bridge + anggota ---
# Format keluaran (kedua OS, dipakai GET /api/v1/bridges):
#   == <nama> ==
#     flags=<...>
#     ether <mac>
#     inet <addr> ...
#     member: <iface> flags=<...>
_is_bridge_linux() { [ -d "/sys/class/net/$1/bridge" ]; }
cmd_show() {
    _br="$1"
    if [ "$OS" = "Linux" ]; then
        cmd_show_linux "$_br"
        exit 0
    fi
    if [ -n "$_br" ]; then
        if ! iface_exists "$_br"; then
            echo "$_br not found"
            exit 0
        fi
        _list="$_br"
    else
        _list=$(ifconfig -l 2>/dev/null | tr ' ' '\n' | grep '^bridge[0-9]' || true)
        if [ -z "$_list" ]; then
            echo "(no bridges)"
            exit 0
        fi
    fi
    for _b in $_list; do
        echo "== $_b =="
        ifconfig "$_b" 2>/dev/null | grep -E "flags|ether|inet |member:" | sed 's/^/  /'
    done
    exit 0
}

cmd_show_linux() {
    # $1 = nama bridge opsional. Bridge = iface dengan
    # /sys/class/net/<nama>/bridge. Anggota = /sys/class/net/<br>/brif/*.
    _br="$1"
    if [ -n "$_br" ]; then
        if ! _is_bridge_linux "$_br"; then
            echo "$_br not found"
            return 0
        fi
        _list="$_br"
    else
        _list=""
        for _d in /sys/class/net/*; do
            _n=$(basename "$_d")
            [ -d "$_d/bridge" ] && _list="$_list $_n"
        done
        if [ -z "$_list" ]; then
            echo "(no bridges)"
            return 0
        fi
    fi
    for _b in $_list; do
        echo "== $_b =="
        _l1=$(ip -d link show "$_b" 2>/dev/null | head -1)
        _flags=$(printf '%s' "$_l1" | sed -n 's/^[^<]*\(<[^>]*>\).*/\1/p')
        _mtu=$(printf '%s' "$_l1" | sed -n 's/.* mtu \([0-9]*\).*/\1/p')
        echo "  flags=${_flags} mtu ${_mtu}"
        ip -d link show "$_b" 2>/dev/null | sed -n 's/^[[:space:]]*link\/ether \([0-9a-f:]*\).*/  ether \1/p'
        # Alamat kanonis: "inet <addr> --> <peer>" (bila PtP) atau
        # "inet <addr>" — buang noise `ip -o` (scope/brd/valid_lft dan
        # backslash lanjutan baris) supaya parser API tidak warning.
        ip -o addr show "$_b" 2>/dev/null | awk '
            $3 == "inet" || $3 == "inet6" {
                line = "  " $3 " " $4
                for (i = 5; i <= NF; i++) {
                    if ($i == "peer" && i + 1 <= NF) { line = line " --> " $(i+1); break }
                }
                print line
            }'
        for _m in /sys/class/net/"$_b"/brif/*; do
            [ -e "$_m" ] || continue
            _mn=$(basename "$_m")
            _ml=$(bridge link show dev "$_mn" 2>/dev/null | head -1)
            if [ -z "$_ml" ]; then
                _ml=$(ip -d link show "$_mn" 2>/dev/null | head -1)
                _ml=$(printf '%s' "$_ml" | sed -e 's/^[0-9]*: [^:]*: //')
            else
                _ml=$(printf '%s' "$_ml" | sed -e 's/^[0-9]*: [^:]*: //')
            fi
            echo "  member: $_mn flags=$_ml"
        done
    done
    return 0
}

# --- dispatch ---
RT_SBIN=$(dirname "$0" 2>/dev/null || echo /opt/titian/sbin)
case "$1" in
    create)     shift; cmd_create "$@" ;;
    destroy)    shift; cmd_destroy "$@" ;;
    add-member) shift; cmd_add_member "$@" ;;
    del-member) shift; cmd_del_member "$@" ;;
    show)       shift; cmd_show "$@" ;;
    *) echo "usage: $PROG <create|destroy|add-member|del-member|show> ..." >&2; exit 2 ;;
esac
