#!/bin/sh
# TITIAN Fase 1 — generator BIRD per section.
# Urutan wajib: render -> backup config lama -> bird -p -c (cek sintaks;
# gagal = BERHENTI, tidak ada terap paksa) -> birdc configure.
# Section hidup di /opt/titian/etc/bird.d/<section>.conf; bird.conf
# dipotong per marker gaya rtcli (#-BGP-# ... #-ENDBGP-#, dst).
# Satu section ditulis ulang tanpa menyentuh section lain.
# POSIX sh.
OS=$(uname -s)
ROOT=${TITIAN_ROOT:-/opt/titian}
err() { echo "Error: $*" >&2; exit 33; }

conf_path() {
    if [ "$OS" = "FreeBSD" ]; then
        echo "/usr/local/etc/bird.conf"
    else
        echo "/etc/bird/bird.conf"
    fi
}

bird_bin() {
    command -v bird 2>/dev/null || { [ -x /usr/sbin/bird ] && echo /usr/sbin/bird; } || \
        { [ -x /usr/local/sbin/bird ] && echo /usr/local/sbin/bird; } || echo bird
}

birdc_bin() {
    command -v birdc 2>/dev/null || { [ -x /usr/sbin/birdc ] && echo /usr/sbin/birdc; } || \
        { [ -x /usr/local/sbin/birdc ] && echo /usr/local/sbin/birdc; } || echo birdc
}

# section -> MARKER (tanpa #- pembungkus)
marker_of() {
    case "$1" in
        function) echo "FUNCTION" ;;
        filter)   echo "FILTER" ;;
        protocol) echo "PROTOCOL" ;;
        static)   echo "PROTOCOL-STATIC" ;;
        bgp)      echo "BGP" ;;
        ospf)     echo "OSPF" ;;
        direct)   echo "DIRECT" ;;
        bfd)      echo "BFD" ;;
        pipe)     echo "PIPE" ;;
        *)        err "unknown section: $1 (function|filter|protocol|static|bgp|ospf|direct|bfd|pipe)" ;;
    esac
}

render() {
    # $1=section -> cetak bird.conf baru ke stdout; gagal bila marker hilang
    local section=$1 mark sm em conf src
    mark=$(marker_of "$section")
    sm="#-${mark}-#"
    em="#-END${mark}-#"
    conf=$(conf_path)
    src="$ROOT/etc/bird.d/$section.conf"
    [ -f "$src" ] || err "section source does not exist: $src"
    [ -f "$conf" ] || err "bird.conf does not exist: $conf"
    grep -qF -- "$sm" "$conf" || err "marker $sm not found in $conf"
    grep -qF -- "$em" "$conf" || err "marker $em not found in $conf"
    awk -v sm="$sm" -v em="$em" -v src="$src" '
        $0 == sm { print; while ((getline line < src) > 0) print line; skip = 1; next }
        $0 == em { skip = 0; print; next }
        skip { next }
        { print }
    ' "$conf"
}

do_check() {
    # $1=section: render + parse saja, tanpa tulis
    local section=$1 tmp bird
    tmp=$(mktemp /tmp/titian-bird-check.XXXXXX) || err "mktemp failed"
    render "$section" > "$tmp" || { rm -f "$tmp"; exit 33; }
    bird=$(bird_bin)
    if "$bird" -p -c "$tmp" 2>&1; then
        echo "parse OK: section $section"
        rm -f "$tmp"
        return 0
    else
        echo "parse FAILED: section $section (no changes applied)" >&2
        rm -f "$tmp"
        exit 33
    fi
}

do_generate() {
    # $1=section: render -> backup -> parse -> terap -> birdc configure
    local section=$1 tmp bird birdc conf bakdir ts
    tmp=$(mktemp /tmp/titian-bird-gen.XXXXXX) || err "mktemp failed"
    render "$section" > "$tmp" || { rm -f "$tmp"; exit 33; }
    bird=$(bird_bin)
    if ! out=$("$bird" -p -c "$tmp" 2>&1); then
        echo "$out" >&2
        echo "parse FAILED: section $section (no changes applied)" >&2
        rm -f "$tmp"
        exit 33
    fi
    conf=$(conf_path)
    bakdir="$ROOT/etc/bird-backup"
    mkdir -p "$bakdir" || err "failed to mkdir $bakdir"
    ts=$(date +%Y%m%d-%H%M%S)
    cp -f "$conf" "$bakdir/bird.conf.$ts" || { rm -f "$tmp"; err "failed to back up $conf"; }
    cp -f "$conf" "$bakdir/bird.conf.bak"
    cat "$tmp" > "$conf" || { rm -f "$tmp"; err "failed to write $conf (backup: $bakdir/bird.conf.$ts)"; }
    rm -f "$tmp"
    echo "backup: $bakdir/bird.conf.$ts"
    echo "parse OK: section $section"
    birdc=$(birdc_bin)
    echo "--- birdc configure ---"
    out=$("$birdc" configure 2>&1); rc=$?
    echo "$out" | grep -v '^BIRD'
    if [ "$rc" -ne 0 ]; then
        echo "WARNING: birdc configure failed (config already written; backup: $bakdir/bird.conf.$ts)" >&2
        exit 33
    fi
}

titian_version() {
    # Versi paket titian (dpkg di Linux, pkg di FreeBSD); kosong bila gagal.
    if [ "$OS" = "FreeBSD" ]; then
        pkg info titian 2>/dev/null | sed -n 's/^Version[[:space:]]*:[[:space:]]*//p' | head -1
    else
        dpkg-query -W -f='${Version}' titian 2>/dev/null
    fi
}

bird_full_version() {
    # "2.17.6" dari `birdc show status` ("BIRD 2.17.6 ready.").
    _birdc=$(birdc_bin)
    "$_birdc" show status 2>/dev/null | head -1 | sed -n 's/^BIRD \([0-9][0-9.]*\).*/\1/p'
}

bird_pid() {
    if command -v pgrep >/dev/null 2>&1; then
        pgrep -x bird 2>/dev/null | head -1
    else
        ps -ax 2>/dev/null | awk '$5=="bird" || $NF=="bird" {print $1; exit}'
    fi
}

bird_enabled() {
    # return 0 bila BIRD di-enable di boot (systemd Linux / rc.conf FreeBSD).
    if [ "$OS" = "FreeBSD" ]; then
        grep -q '^bird_enable="YES"' /etc/rc.conf 2>/dev/null
    else
        systemctl is-enabled bird 2>/dev/null | grep -q '^enabled'
    fi
}

do_show_version() {
    # Format meniru titian-bird.sh BSDRP (dipakai GET /api/v1/nas/status):
    #   TITIAN 0.2.0, bird_version=2 (BIRD 2.17.6), FRR - (not installed)
    # FreeBSD: "BSDRP <ver><build>, ..." (sama, tanpa kata TITIAN).
    _tv=$(titian_version); [ -n "$_tv" ] || _tv="unknown"
    _bv=$(bird_full_version)
    if [ -n "$_bv" ]; then
        _major=$(printf '%s' "$_bv" | cut -d. -f1)
        if [ "$OS" = "FreeBSD" ]; then
            _bs="BSDRP"; _build=""
            if [ -f /etc/version.build ]; then
                _v=$(grep -E '^(version|bsdrp_version)=' /etc/version.build 2>/dev/null | head -1 | cut -d= -f2-)
                _b=$(grep -E '^(build|version\.build|n)=' /etc/version.build 2>/dev/null | head -1 | cut -d= -f2-)
                [ -n "$_v" ] && _bs="BSDRP $_v"
                [ -n "$_b" ] && _build=" ($_b)"
            fi
            echo "$_bs$_build, bird_version=$_major (BIRD $_bv), FRR - (not installed)"
        else
            echo "TITIAN $_tv, bird_version=$_major (BIRD $_bv), FRR - (not installed)"
        fi
    else
        if [ "$OS" = "FreeBSD" ]; then
            echo "BSDRP, bird_version=none (BIRD not installed), FRR - (not installed)"
        else
            echo "TITIAN $_tv, bird_version=none (BIRD not installed), FRR - (not installed)"
        fi
    fi
}

do_show_routing() {
    # Dipakai GET /api/v1/routing (teks).
    _bv=$(bird_full_version)
    _pid=$(bird_pid)
    _ben=no; bird_enabled && _ben="enabled"
    if [ -n "$_bv" ]; then
        _major=$(printf '%s' "$_bv" | cut -d. -f1)
        if [ -n "$_pid" ]; then _brn="running, pid $_pid"; else _brn="not running"; fi
        echo "Routing daemon: BIRD $_bv (bird$_major, $_ben, $_brn)"
    else
        echo "Routing daemon: BIRD not installed"
    fi
    echo "FRR: disabled, not running"
}

case "${1:-}" in
    conf-path) conf_path ;;
    check)     do_check "${2:-}" ;;
    generate)  do_generate "${2:-}" ;;
    show-version) do_show_version ;;
    show-routing) do_show_routing ;;
    *) echo "Usage: $0 {conf-path|check|generate|show-version|show-routing} [section]" >&2; exit 2 ;;
esac
