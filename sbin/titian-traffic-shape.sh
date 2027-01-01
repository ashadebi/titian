#!/bin/sh
# titian-traffic-shape.sh -- Linux read backend for traffic shaping.
# Linux shaping state lives in tc (qdisc/class/filter); the pipe /
# queue / rule / profile objects of the other platform have no
# direct tc equivalent, so those views answer empty-but-valid and
# the raw tc state is exposed via show / show-sched / stats.
TC=$(command -v tc 2>/dev/null || true)
[ -n "$TC" ] || [ ! -x /usr/sbin/tc ] || TC=/usr/sbin/tc

case "${1:-}" in
    show)
        if [ -z "$TC" ]; then
            echo "traffic-shape: no"
            echo "(tc tidak terpasang)"
            exit 0
        fi
        # Shaping = any class, or a qdisc other than the defaults
        # (noqueue / fq_codel / pfifo_fast).
        if [ -n "$("$TC" class show 2>/dev/null)" ] || \
           "$TC" qdisc show 2>/dev/null | grep -qvE 'qdisc (noqueue|fq_codel|pfifo_fast) '; then
            echo "traffic-shape: yes"
        else
            echo "traffic-shape: no"
        fi
        echo "-- tc qdisc:"
        "$TC" qdisc show 2>/dev/null
        echo "-- tc class:"
        "$TC" class show 2>/dev/null
        echo "-- tc filter:"
        "$TC" filter show 2>/dev/null
        ;;
    show-profile)
        if [ -n "${2:-}" ]; then
            echo "(no profile $2)"
        else
            echo "profiles:"
            echo "(no profiles)"
            echo "bindings:"
            echo "(none)"
        fi
        ;;
    show-pipe)  echo "(no pipes)" ;;
    show-queue) echo "(no queues)" ;;
    show-rule)  echo "(no rules)" ;;
    show-sched)
        if [ -z "$TC" ]; then echo "(no schedulers)"; exit 0; fi
        "$TC" qdisc show 2>/dev/null | awk '
            /^qdisc / { printf "sched %s-%s type %s\n", $5, $2, $2 }'
        ;;
    stats)
        if [ -z "$TC" ]; then
            echo "== qdisc =="
            echo "(tc tidak terpasang)"
            exit 0
        fi
        echo "NOTE: Linux tc statistics (qdisc/class/filter)"
        echo "== qdisc =="
        "$TC" -s qdisc show 2>/dev/null
        echo "== class =="
        "$TC" -s class show 2>/dev/null
        echo "== filter =="
        "$TC" -s filter show 2>/dev/null
        ;;
    *) echo "Usage: $0 {show|show-profile [name]|show-pipe|show-queue|show-rule|show-sched|stats}" >&2; exit 2 ;;
esac
