#!/bin/sh
# titian-wireguard.sh -- Linux read backend for WireGuard.
# Live state from `wg show` when the tool and interfaces exist;
# configured state from netstate wireguard/*.conf when present.
# Neither present is empty-but-valid, not an error.
STATE_DIR="${TITIAN_STATE_ROOT:-/etc/titian}/netstate/wireguard"
WG=$(command -v wg 2>/dev/null || true)
[ -n "$WG" ] || [ ! -x /usr/bin/wg ] || WG=/usr/bin/wg

live_ifaces() {
    [ -n "$WG" ] || return 0
    "$WG" show interfaces 2>/dev/null
}

case "${1:-}" in
    show)
        _found=0
        for _if in $(live_ifaces); do
            _found=1
            _addr=$(ip -4 -o addr show dev "$_if" 2>/dev/null | awk '{print $4}' | head -1)
            [ -n "$_addr" ] || _addr=unset
            _port=$("$WG" show "$_if" listen-port 2>/dev/null)
            [ -n "$_port" ] || _port=51820
            _peers=$("$WG" show "$_if" peers 2>/dev/null | wc -l)
            echo "$_if: yes, addr $_addr, port $_port, peers $_peers, up (interface ada)"
        done
        if [ "$_found" = 0 ] && [ -d "$STATE_DIR" ]; then
            for _f in "$STATE_DIR"/*.conf; do
                [ -f "$_f" ] || continue
                _found=1
                _name=$(basename "$_f" .conf)
                _en=$(awk '$1=="enable"{print $2}' "$_f" | head -1); [ -n "$_en" ] || _en=no
                _addr=$(awk '$1=="address"{print $2}' "$_f" | head -1); [ -n "$_addr" ] || _addr=unset
                _port=$(awk '$1=="listen-port"{print $2}' "$_f" | head -1); [ -n "$_port" ] || _port=51820
                _peers=$(grep -c '^peer ' "$_f" 2>/dev/null || echo 0)
                echo "$_name: $_en, addr $_addr, port $_port, peers $_peers, down (interface belum dibuat)"
            done
        fi
        if [ "$_found" = 0 ]; then
            echo "(no WireGuard interfaces configured)"
            exit 0
        fi
        if [ -n "$WG" ] && [ -n "$(live_ifaces)" ]; then
            echo "-- wg show:"
            "$WG" show 2>/dev/null
        fi
        ;;
    show-one)
        _name=${2:-}
        case "$_name" in wg[0-9]|wg[0-9][0-9]) ;; *)
            echo "Error: nama interface harus wg<N>" >&2; exit 2 ;; esac
        _f="$STATE_DIR/$_name.conf"
        if [ -f "$_f" ]; then
            # Never print key material.
            grep -vE 'private-key|preshared' "$_f"
        else
            echo "enable no"
        fi
        echo "-- live:"
        if [ -n "$WG" ] && "$WG" show "$_name" >/dev/null 2>&1; then
            "$WG" show "$_name" 2>/dev/null | sed 's/^/  /'
        else
            echo "  (interface $_name belum dibuat / wg tidak ada)"
        fi
        ;;
    *) echo "Usage: $0 {show|show-one <wgN>}" >&2; exit 2 ;;
esac
