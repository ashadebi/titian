#!/bin/sh
# TITIAN — rekomendasi tuning (READ-ONLY, tidak mengubah apa-apa).
# Hanya membaca: /sys, ethtool -i/-k/-c (query), ip link, ifconfig,
# sysctl -n. TIDAK PERNAH menjalankan ethtool -K/-C, ip link set,
# ifconfig set, atau sysctl -w.
#
# Profil default = ROUTER (box forwarding BIRD). Bila box ini endpoint
# (bukan router), abaikan rekomendasi ip_forward (seharusnya 0).
# Setiap rekomendasi mencetak perintah CLI Titian persis yang bisa
# dijalankan operator untuk menerapkannya — tool ini sendiri tidak
# menerapkannya.
#
# Graceful degradation: ethtool tidak ada -> bagian offload/coalesce
# dilewati dengan catatan; fitur [fixed] driver -> tidak direkomendasikan
# diubah; interface tanpa dukungan suatu fitur -> dilewati diam-diam
# untuk fitur itu.
# POSIX sh (jalan di dash Debian dan sh FreeBSD).
set -u
OS=$(uname -s)

say() { echo "$*"; }
rec() {
    # $1=perintah titian $2=alasan
    echo "  RECOMMENDATION: $1"
    echo "    alasan: $2"
}
ok() { echo "  OK: $*"; }
note() { echo "  NOTE: $*"; }

# ---------- sysctl (kedua OS) ----------
sysctl_section_linux() {
    say "== Sysctl (Linux, router profile) =="
    _v=$(sysctl -n net.ipv4.ip_forward 2>/dev/null || echo "?")
    if [ "$_v" = "1" ]; then ok "net.ipv4.ip_forward=1 (forwarding active)"; else rec "system sysctl net.ipv4.ip_forward 1" "router must forward packets between interfaces (currently: $_v). If this box is an endpoint, it must be 0 instead."; fi
    _v=$(sysctl -n net.ipv6.conf.all.forwarding 2>/dev/null || echo "?")
    if [ "$_v" = "1" ]; then ok "net.ipv6.conf.all.forwarding=1"; else rec "system sysctl net.ipv6.conf.all.forwarding 1" "forwarding IPv6 for router dual-stack (current: $_v)."; fi
    for k in net.ipv4.conf.all.rp_filter net.ipv4.conf.default.rp_filter; do
        _v=$(sysctl -n "$k" 2>/dev/null || echo "?")
        case "$_v" in
            2) ok "$k=2 (loose)" ;;
            *) rec "system sysctl $k 2" "strict (1) rejects packets from unexpected paths and breaks asymmetric routing; loose (2) still filters coarse spoofing without breaking asymmetric routes (currently: $_v)." ;;
        esac
    done
    _v=$(sysctl -n net.core.netdev_max_backlog 2>/dev/null || echo "?")
    case "$_v" in
        ''|'[?]') ;;
        *) if [ "$_v" -ge 5000 ] 2>/dev/null; then ok "net.core.netdev_max_backlog=$_v"; else rec "system sysctl net.core.netdev_max_backlog 5000" "queue incoming packets before processed; small value causes drop RX during bursts (current: $_v)."; fi ;;
    esac
    _v=$(sysctl -n net.core.rmem_max 2>/dev/null || echo "?")
    case "$_v" in
        ''|'[?]') ;;
        *) if [ "$_v" -ge 16777216 ] 2>/dev/null; then ok "net.core.rmem_max=$_v"; else rec "system sysctl net.core.rmem_max 16777216" "buffer socket maximum; increase this just not yet berefek without tcp_rmem (current: $_v)."; fi ;;
    esac
    _v=$(sysctl -n net.core.wmem_max 2>/dev/null || echo "?")
    case "$_v" in
        ''|'[?]') ;;
        *) if [ "$_v" -ge 16777216 ] 2>/dev/null; then ok "net.core.wmem_max=$_v"; else rec "system sysctl net.core.wmem_max 16777216" "like rmem_max, for the send direction (current: $_v)."; fi ;;
    esac
    _v=$(sysctl -n net.ipv4.tcp_rmem 2>/dev/null || echo "?")
    case "$_v" in
        ''|'[?]') ;;
        *) _max=$(echo "$_v" | awk '{print $3}')
            if [ "${_max:-0}" -ge 16777216 ] 2>/dev/null; then ok "net.ipv4.tcp_rmem=$_v"; else rec "system sysctl net.ipv4.tcp_rmem \"4096 87380 16777216\"" "TCP buffer (min/default/max); a small max limits throughput of long-distance/high-latency sessions such as BGP between POPs (currently: $_v)."; fi ;;
    esac
    _v=$(sysctl -n net.ipv4.tcp_wmem 2>/dev/null || echo "?")
    case "$_v" in
        ''|'[?]') ;;
        *) _max=$(echo "$_v" | awk '{print $3}')
            if [ "${_max:-0}" -ge 16777216 ] 2>/dev/null; then ok "net.ipv4.tcp_wmem=$_v"; else rec "system sysctl net.ipv4.tcp_wmem \"4096 65536 16777216\"" "like tcp_rmem, for the send direction (current: $_v)."; fi ;;
    esac
}
sysctl_section_freebsd() {
    say "== Sysctl (FreeBSD, router profile) =="
    _v=$(sysctl -n net.inet.ip.forwarding 2>/dev/null || echo "?")
    if [ "$_v" = "1" ]; then ok "net.inet.ip.forwarding=1 (forwarding active)"; else rec "system sysctl net.inet.ip.forwarding 1" "router must forward packets between interfaces (currently: $_v). If this box is an endpoint, it must be 0 instead."; fi
    _v=$(sysctl -n net.inet6.ip6.forwarding 2>/dev/null || echo "?")
    if [ "$_v" = "1" ]; then ok "net.inet6.ip6.forwarding=1"; else rec "system sysctl net.inet6.ip6.forwarding 1" "forwarding IPv6 for router dual-stack (current: $_v)."; fi
    _v=$(sysctl -n net.inet.tcp.sendbuf_max 2>/dev/null || echo "?")
    case "$_v" in
        ''|'[?]') ;;
        *) if [ "$_v" -ge 16777216 ] 2>/dev/null; then ok "net.inet.tcp.sendbuf_max=$_v"; else rec "system sysctl net.inet.tcp.sendbuf_max 16777216" "buffer send TCP maximum; small membatasi throughput session distance far (current: $_v)."; fi ;;
    esac
    _v=$(sysctl -n net.inet.tcp.recvbuf_max 2>/dev/null || echo "?")
    case "$_v" in
        ''|'[?]') ;;
        *) if [ "$_v" -ge 16777216 ] 2>/dev/null; then ok "net.inet.tcp.recvbuf_max=$_v"; else rec "system sysctl net.inet.tcp.recvbuf_max 16777216" "like sendbuf_max, for the receive direction (current: $_v)."; fi ;;
    esac
    note "FreeBSD does not have rp_filter like Linux (no recommendation equivalent)."
}

# ---------- interface: Linux ----------
iface_linux() {
    local iface=$1 drv speed mtu qlen
    say "== Interface $iface (Linux) =="
    drv=$(ethtool -i "$iface" 2>/dev/null | awk -F': ' '/^driver:/{print $2; exit}')
    [ -n "$drv" ] && say "  driver: $drv" || say "  driver: (not terbaca — ethtool not available?)"
    mtu=$(cat "/sys/class/net/$iface/mtu" 2>/dev/null || echo "?")
    qlen=$(cat "/sys/class/net/$iface/tx_queue_len" 2>/dev/null || echo "?")
    say "  current mtu: $mtu | current txqueuelen: $qlen"
    case "$mtu" in
        1500) note "mtu 1500 = safe default. Jumbo 9000 only if the ENTIRE path supports it; if so: interface ethernet $iface -> mtu 9000." ;;
        9000) ok "mtu 9000 (jumbo) — ensure the entire path supports it; if not, large packets are dropped." ;;
        *) note "mtu $mtu not 1500/9000 — ensure disengaja (ensure path + peer sepakat)." ;;
    esac
    if command -v ethtool >/dev/null 2>&1; then
        speed=$(ethtool "$iface" 2>/dev/null | awk -F': ' '/^[[:space:]]*Speed:/{print $2; exit}')
        [ -n "$speed" ] && say "  speed link: $speed"
        case "$speed" in
            10000Mb/s)
                if [ "$qlen" = "10000" ]; then ok "txqueuelen 10000 match for 10G"; else rec "interface ethernet $iface -> qlen 10Gbit" "queue send 10000 for 10G (current: $qlen)."; fi ;;
            1000Mb/s)
                if [ "$qlen" = "1000" ]; then ok "txqueuelen 1000 match for 1G"; else rec "interface ethernet $iface -> qlen 1Gbit" "queue send 1000 for 1G (current: $qlen)."; fi ;;
            *) note "speed link not terbaca ($speed) — recommendation qlen skipped." ;;
        esac
        # offload: hanya fitur yang dikenal + tidak [fixed]
        ethtool -k "$iface" 2>/dev/null | while read -r line; do
            case "$line" in
                'tcp-segmentation-offload: '*) _f=tso ;;
                'generic-segmentation-offload: '*) _f=gso ;;
                'generic-receive-offload: '*) _f=gro ;;
                'large-receive-offload: '*) _f=lro ;;
                'rx-checksumming: '*) _f=rx ;;
                'tx-checksumming: '*) _f=tx ;;
                'scatter-gather: '*) _f=sg ;;
                *) continue ;;
            esac
            _val=${line#*: }; _state=${_val%% *}; _fixed=""
            case "$_val" in *'[fixed]'*) _fixed=1 ;; esac
            if [ -n "$_fixed" ]; then
                note "$_f: $_state [fixed driver] — cannot be changed, skipped."
                continue
            fi
            case "$_f:$_state" in
                'lro:on') rec "interface ethernet $iface -> options -> no lro" "Hardware LRO MUST be off on routers/bridges because it can break forwarding semantics; use GRO (software) instead." ;;
                'lro:off') ok "lro off (correct for router)" ;;
                'tso:off') rec "interface ethernet $iface -> options -> tso on" "TSO off burden CPU for traffic local (session BGP/manajemen that berasal from box this)." ;;
                'gso:off') rec "interface ethernet $iface -> options -> gso on" "GSO off burden CPU for traffic local." ;;
                'gro:off') rec "interface ethernet $iface -> options -> gro on" "GRO off burden CPU receive; GRO safe for router (berbeda with LRO hardware)." ;;
                'rx:off') rec "interface ethernet $iface -> options -> rx on" "checksum receive by NIC saves CPU; almost always on." ;;
                'tx:off') rec "interface ethernet $iface -> options -> tx on" "checksum transmit by NIC saves CPU; almost always on." ;;
                'sg:off') rec "interface ethernet $iface -> options -> sg on" "scatter-gather is prasyarat TSO/GSO; off membatasi offload other." ;;
                *) ok "$_f $_state" ;;
            esac
        done
        _c=$(ethtool -c "$iface" 2>/dev/null)
        _rxu=$(echo "$_c" | awk '/^RX-usecs:/{print $2}')
        _arx=$(echo "$_c" | awk '/^Adaptive RX:/{print $3}')
        if [ -n "$_rxu" ]; then
            case "$_rxu" in
                0) note "rx-usecs 0 = immediate interrupt (lowest latency, highest CPU). For high throughput consider: interface ethernet $iface -> options -> rx-usecs 125." ;;
                *) if [ "$_rxu" -gt 500 ] 2>/dev/null; then note "rx-usecs $_rxu high: saves CPU but latency up; for latency low consider 125 or 0."; else ok "rx-usecs $_rxu (inside range wajar)."; fi ;;
            esac
        fi
        if [ -n "$_arx" ]; then
            case "$_arx" in
                off) note "adaptive-rx off. For mixed load (sometimes idle, sometimes bursty) consider: interface ethernet $iface -> options -> adaptive-rx on." ;;
                *) ok "adaptive-rx $_arx" ;;
            esac
        fi
    else
        note "ethtool not found — offload/coalesce/speed section skipped (install ethtool for full recommendations)."
    fi
}

# ---------- interface: FreeBSD ----------
iface_freebsd() {
    local iface=$1 out opts
    say "== Interface $iface (FreeBSD) =="
    out=$(ifconfig "$iface" 2>/dev/null) || { note "cannot be read, skipped."; return 0; }
    say "  mtu current: $(echo "$out" | awk '{for(i=1;i<=NF;i++) if ($i == "mtu") {print $(i+1); exit}}')"
    # token options=<> dipisah koma, cocok PERSIS (bukan substring:
    # VLAN_HWTSO bukan TSO, RXCSUM_IPV6 bukan RXCSUM)
    _toks=$(echo "$out" | awk '/^[[:space:]]options=/{print; exit}' | sed 's/.*<//; s/>.*//')
    say "  options=<$_toks>"
    _has() { case ",$_toks," in *",$1,"*) return 0 ;; *) return 1 ;; esac; }
    if _has TSO4 || _has TSO6; then ok "tso active (TSO4/TSO6)"; else rec "interface ethernet $iface -> options -> tso on" "TSO off burden CPU for traffic local (if driver supports)."; fi
    if _has LRO; then rec "interface ethernet $iface -> options -> no lro" "LRO must be off in router/bridge because can damage semantics forwarding."; else ok "lro off (correct for router)"; fi
    if _has RXCSUM; then ok "rxcsum active"; else rec "interface ethernet $iface -> options -> rx on" "checksum receive by NIC saves CPU (if driver supports)."; fi
    if _has TXCSUM; then ok "txcsum active"; else rec "interface ethernet $iface -> options -> tx on" "checksum transmit by NIC saves CPU (if driver supports)."; fi
    note "gro/gso/sg does not have ifconfig equivalent in FreeBSD — not evaluated."
    note "coalesce does not have generic equivalent in FreeBSD — not evaluated."
    note "qlen (txqueuelen) has no equivalent in FreeBSD — not evaluated."
}

say "TITIAN tuning recommendations ($OS) — READ-ONLY, nothing changed"
say "Profile: ROUTER (BIRD forwarding). If this box is an endpoint, ignore the ip_forward recommendation."
say ""
if [ "$OS" = "FreeBSD" ]; then
    for i in $(ifconfig -l 2>/dev/null); do
        case "$i" in lo*|pflog*|pfsync*) continue ;; esac
        iface_freebsd "$i"
        say ""
    done
    sysctl_section_freebsd
else
    for d in /sys/class/net/*; do
        [ -d "$d" ] || continue
        i=$(basename "$d")
        case "$i" in lo) continue ;; esac
        iface_linux "$i"
        say ""
    done
    sysctl_section_linux
fi
say ""
say "Done. Run the RECOMMENDATION commands above via the Titian CLI if you agree — this tool does not change anything."
