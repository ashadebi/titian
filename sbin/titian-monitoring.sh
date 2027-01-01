#!/bin/sh
# titian-monitoring.sh -- Linux read backend for monitoring services
# and per-interface bandwidth.
# show: one line per known exporter/agent:
#   <proc> (port <p>): intent <yes|no>, rc <YES|NO|?>, <running|not running>
# bandwidth <seconds>: sample /proc/net/dev twice, print a rate table.
svc_line() {
    _proc=$1; _port=$2; _unit=$3
    if pgrep -x "$_proc" >/dev/null 2>&1; then _run="running"; _intent=yes
    else _run="not running"; _intent=no; fi
    _en=$(systemctl is-enabled "$_unit" 2>/dev/null || echo "?")
    case "$_en" in
        enabled) _rc=YES; _intent=yes ;;
        disabled) _rc=NO ;;
        *) _rc="?" ;;
    esac
    echo "$_proc (port $_port): intent $_intent, rc $_rc, $_run"
}

case "${1:-}" in
    show)
        case "${2:-}" in
            ""|snmp)          svc_line snmpd 161 snmpd.service ;;
        esac
        case "${2:-}" in
            ""|node-exporter) svc_line node_exporter 9100 prometheus-node-exporter.service ;;
        esac
        case "${2:-}" in
            ""|bird-exporter) svc_line bird_exporter 9324 bird-exporter.service ;;
        esac
        case "${2:-}" in
            ""|nfacctd)       svc_line nfacctd 2055 nfacctd.service ;;
        esac
        ;;
    bandwidth)
        _sec=${2:-1}
        case "$_sec" in *[!0-9]*|"") echo "Usage: $0 bandwidth <seconds>" >&2; exit 2 ;; esac
        _snap() { awk -F'[: ]+' 'NR>2 {print $2, $3, $11}' /proc/net/dev; }
        _a=$(_snap)
        sleep "$_sec"
        _b=$(_snap)
        echo "Interface RX TX Total"
        printf '%s\n%s\n' "$_a" "$_b" | awk -v sec="$_sec" '
            NF==3 && !seen[$1] { rx[$1]=$2; tx[$1]=$3; seen[$1]=1; next }
            NF==3 {
                if ($1=="lo") next
                r=($2-rx[$1])*8/sec/1000000; t=($3-tx[$1])*8/sec/1000000
                if (r<0) r=0; if (t<0) t=0
                printf "%s %.2f Mbps %.2f Mbps %.2f Mbps\n", $1, r, t, r+t
            }'
        ;;
    *) echo "Usage: $0 {show [service]|bandwidth <seconds>}" >&2; exit 2 ;;
esac
