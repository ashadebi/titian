#!/bin/sh
# titian-frr.sh -- Linux read backend for FRR via vtysh.
# FRR is not part of the Debian package: when vtysh is absent the
# status views answer rc=0 with a not-running marker and the data
# views fail with "belum jalan" so the API returns 200
# available:false + reason instead of 500.
VTYSH=$(command -v vtysh 2>/dev/null || true)
[ -n "$VTYSH" ] || [ ! -x /usr/bin/vtysh ] || VTYSH=/usr/bin/vtysh

zebra_pid() { pgrep -x zebra 2>/dev/null | head -1; }

case "${1:-}" in
    show)
        if [ -z "$VTYSH" ]; then
            echo "FRR: unavailable (intent: no, rc: disabled, not running - vtysh not installed)"
            echo "(FRR tidak terpasang di Linux; BIRD adalah daemon routing bawaan)"
            exit 0
        fi
        _ver=$("$VTYSH" -c "show version" 2>/dev/null | head -1)
        _pid=$(zebra_pid)
        if [ -n "$_pid" ]; then
            echo "FRR: ${_ver:-unknown} (intent: yes, rc: enabled, running, pid $_pid)"
        else
            echo "FRR: ${_ver:-unknown} (intent: yes, rc: enabled, not running)"
        fi
        "$VTYSH" -c "show version" 2>/dev/null
        ;;
    show-version)
        if [ -z "$VTYSH" ]; then
            echo "FRR - (not running)"
            echo "(vtysh tidak terpasang)"
            exit 0
        fi
        _pid=$(zebra_pid)
        _ver=$("$VTYSH" -c "show version" 2>/dev/null | sed -n 's/.*FRRouting \([0-9.]*\).*/\1/p' | head -1)
        if [ -n "$_pid" ]; then
            echo "FRR ${_ver:-unknown} (running, pid $_pid)"
        else
            echo "FRR ${_ver:-unknown} (not running)"
        fi
        "$VTYSH" -c "show version" 2>/dev/null
        ;;
    show-ip-bgp|show-ip-bgp-summary|show-ip-ospf|show-ip-ospf-neighbor|show-ip-route)
        if [ -z "$VTYSH" ] || [ -z "$(zebra_pid)" ]; then
            echo "FRR belum jalan (vtysh/zebra tidak tersedia di Linux)" >&2
            exit 1
        fi
        case "$1" in
            show-ip-bgp)          exec "$VTYSH" -c "show ip bgp" ;;
            show-ip-bgp-summary)  exec "$VTYSH" -c "show ip bgp summary" ;;
            show-ip-ospf)         exec "$VTYSH" -c "show ip ospf" ;;
            show-ip-ospf-neighbor) exec "$VTYSH" -c "show ip ospf neighbor" ;;
            show-ip-route)        exec "$VTYSH" -c "show ip route" ;;
        esac
        ;;
    *) echo "Usage: $0 {show|show-version|show-ip-bgp|show-ip-bgp-summary|show-ip-ospf|show-ip-ospf-neighbor|show-ip-route}" >&2; exit 2 ;;
esac
