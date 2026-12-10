#!/bin/sh
# titian-global.sh — Opsi global + definisi tabel + MPLS domain BIRD
# untuk Titian/klish (BATCH B6, BIRD 2.16.1 Bab 3.2/3.3/3.6 + Bab 2.2).
# Pola sama seperti titian-bgp.sh / titian-function.sh: intent di
# /etc/titian/bird-global.conf (satu baris per fakta, dipersistenkan
# via titian-cfg.sh), generate menulis section BIRD
# /etc/titian/bird.d/global.conf lalu memanggil
# titian-bird.sh generate global (marker #-GLOBAL-# di bird.conf).
#
# Format bird-global.conf (satu baris per fakta):
#   include <FILE>                          (wildcard diizinkan; maks depth 8)
#   log file <PATH> [limit <N> backup <PATH>] [all|classes <c1,c2,...>]
#   log syslog [name <NAME>] [all|classes <c1,c2,...>]
#   log stderr [all|classes <c1,c2,...>]
#   log udp <ADDR> [port <N>] [all|classes <c1,c2,...>]
#       kelas log: info|warning|error|fatal|debug|trace|remote|auth|bug
#       (tanpa all/classes = semua kelas; limit+backup wajib sepasang)
#   debug protocols|channels|tables <all|off|c1,c2,...>
#       protocols: states|routes|filters|interfaces|events|packets
#       channels:  states|routes|filters|events
#       tables:    states|routes|filters (CATATAN BIRD 2.16.1: debug
#       tabel saat ini NO-OP — "for now, this does nothing" — tetap
#       diekspos apa adanya, jangan diandalkan)
#   debug commands <N>                     (0 = tanpa logging)
#   debug latency <on|off>
#   debug latency limit <TIME>             (default BIRD 1 s)
#   watchdog warning <TIME>                (default BIRD 5 s)
#   watchdog timeout <TIME>                (0 = disabled, default BIRD)
#   mrtdump file <PATH>                    (wajib agar MRTdump bisa dipakai)
#   mrtdump protocols <all|off|states|messages,...>
#   hostname <NAME>                        (hostname BIRD; beda dari
#       hostname sistem — default BIRD = uname -n)
#   graceful-restart wait <N>              (detik; default BIRD 240)
#   timeformat <route|protocol|base|log> <FORMAT> [limit <N> <FORMAT2>]
#       FORMAT = shorthand (iso long|iso long ms|iso long us|iso short|
#       iso short ms|iso short us) atau strftime(3) mengandung '%'
#       (mis. "%T.%3f"); limit = detik (shorthand iso short = 72000)
#   router-id-from <POLA...>               (mask "eth*" / prefix / '-'
#       exclude; ALTERNATIF router-id di bgp.conf — keduanya bersamaan
#       DITOLAK saat generate)
#   define <NAMA> <EKSPRESI>               (int | (AA,NN) | (A,B,C) |
#       (rt|ro,A,B) | RD ASN:u32|ASN4:u16|IP:u32 | quad | bytestring
#       (hex:... | from_hex("...") | string hex >=32 digit) | (ekspresi
#       int, mis. (2+1) — nama di dalamnya harus define terdaftar) |
#       "teks" | prefix CIDR | true|false|on|off; nama tidak boleh sama
#       dengan define-int di bgp.conf — B5 hanya literal int)
#   attribute <TIPE> <NAMA>                (TIPE: int|string|ip|quad|
#       bytestring|bgppath|clist|eclist|lclist — BIRD 2.20 MENOLAK bool,
#       prefix, pair, rd ("Custom route attribute of unsupported type");
#       nama tidak boleh sama dengan attribute-int di bgp.conf)
#   table <NETTYPE> <NAMA>                 (NETTYPE: ipv4|ipv6|ipv6-sadr|
#       vpn4|vpn6|roa4|roa6|aspa|flow4|flow6|mpls; nama unik lintas nettype;
#       master4/master6 boleh di-redefine untuk memberi opsi)
#   table-opt <NAMA> <FIELD> <NILAI>       (FIELD: sorted|trie on|off;
#       debug all|off|states|routes|filters; min-settle-time|max-settle-time
#       <TIME>; gc-threshold <N>; gc-period <TIME>)
#   template <PROTO> <NAMA> [from <INDUK>] (PROTO: bgp|rip|static|
#       direct|kernel|device|bfd|pipe; template OSPF DITOLAK — BIRD
#       belum mendukung template+from untuk OSPF; from wajib merujuk
#       template yang sama PROTO-nya; blok template kosong = valid)
#   mpls domain <NAMA>                     (EKSPERIMENTAL — subsistem
#       MPLS BIRD masih eksperimental, bisa berubah backward-incompatible)
#   mpls label-range <DOMAIN> <RANGE> <START> <LENGTH>
#       (START/LENGTH >= 1; label 20-bit: START+LENGTH-1 <= 1048575;
#       range implisit static = 16-1000, dynamic = 1000-10000)
#
# CATATAN B6 — yang TIDAK ada di script ini (sengaja, lihat laporan):
#   vrf / tx priority (3.4-6/3.4-10) = Linux-specific, N/A FreeBSD;
#   eval (3.2-26) = dev-only; konstanta predefined /etc/iproute2/rt_*
#   = path Linux, tidak ada di FreeBSD; export limit SUDAH ada di B1
#   (titian-bgp.sh, jangan duplikasi); `missing lladdr self` (BGP-109)
#   tidak terdokumentasi di mana pun — TIDAK diimplementasi.
#   Channel BGP (ipv6/multicast/mpls/vpn/flow) + blok `mpls { }`
#   per-neighbor ada di titian-bgp.sh (neighbor-set <IP> <CHAN>-<FIELD>).
#
# Urutan emit generate (top-level, sebelum protocol): include -> cli ->
# log -> debug -> watchdog -> mrtdump -> hostname -> graceful restart
# wait -> timeformat -> router id from -> define -> attribute -> table
# -> mpls domain -> template.

STATE_ROOT="${TITIAN_STATE_ROOT:-/etc/titian}"
CONF="$STATE_ROOT/bird-global.conf"
BGP_CONF="$STATE_ROOT/bgp.conf"
# Pager global: output show >1 layar lewat less (titian-page.sh).
# Prologue dipanggil SESUDAH setup warna/TTY bila ada, SEBELUM output pertama.
SBIN_DIR=$(dirname "$0")
. "$SBIN_DIR/titian-page.sh"
# Hanya subcommand baca yang dipager: set/generate/commit TIDAK —
# output-nya harus tetap streaming/langsung, bukan tertahan sampai EXIT.
case "${1:-}" in show*|status) titian_page_begin ;; esac

SECTION_DIR="$STATE_ROOT/bird.d"
SECTION="$SECTION_DIR/global.conf"
PROG="titian-global"
err() { echo "Error($PROG): $*" >&2; exit 33; }
die() { echo "$PROG: $*" >&2; exit 1; }

touch_conf() {
    if [ ! -f "$CONF" ]; then
        mkdir -p "$(dirname "$CONF")" 2>/dev/null
        printf '# bird-global.conf - generated by klish, do not edit by hand\n' > "$CONF" \
            || die "cannot create $CONF"
        chmod 600 "$CONF" 2>/dev/null || true
    fi
}

# upsert <regex-untuk-hapus> <baris-baru>
upsert() {
    _re="$1"; _line="$2"
    touch_conf
    _tmp="$CONF.tmp.$$"
    grep -v "$_re" "$CONF" > "$_tmp" 2>/dev/null || true
    printf '%s\n' "$_line" >> "$_tmp"
    mv "$_tmp" "$CONF" || die "cannot write $CONF"
    chmod 600 "$CONF" 2>/dev/null || true
}

dellines() {
    _re="$1"
    touch_conf
    _tmp="$CONF.tmp.$$"
    grep -v "$_re" "$CONF" > "$_tmp" 2>/dev/null || true
    mv "$_tmp" "$CONF" || die "cannot write $CONF"
}

append_once() { # append_once <baris> — tambah hanya bila belum ada persis
    touch_conf
    grep -qxF "$1" "$CONF" 2>/dev/null || printf '%s\n' "$1" >> "$CONF"
    chmod 600 "$CONF" 2>/dev/null || true
}

# --- validator (semua gagal -> rc 33 via err) ---
valid_uint() { # <nilai> <label> — bilangan >= 0
    case "$1" in ''|*[!0-9]*) err "$2 must be a number >= 0: $1" ;; esac
}
valid_u32() { # <nilai> <label> — 0..4294967295
    valid_uint "$1" "$2"
    [ "$1" -le 4294967295 ] 2>/dev/null || err "$2 must be 0..4294967295: $1"
}
valid_port() { # <nilai> <label> — 1..65535
    valid_uint "$1" "$2"
    [ "$1" -ge 1 ] 2>/dev/null || err "$2 must be 1..65535 (port 0 is invalid): $1"
    [ "$1" -le 65535 ] 2>/dev/null || err "$2 must be 1..65535: $1"
}
valid_name() { # <nilai> <label> — simbol BIRD [A-Za-z0-9_]
    case "$1" in ''|*[!A-Za-z0-9_]*) err "$2 must be a BIRD name [A-Za-z0-9_]: $1" ;; esac
}
valid_symbol() { # <nilai> <label> — simbol BIRD boleh '-' (bird_ident ubah '-' -> '_' saat generate)
    case "$1" in ''|*[!A-Za-z0-9_-]*) err "$2 must be a BIRD name [A-Za-z0-9_-]: $1" ;; esac
}
valid_nospace() { # <nilai> <label> — satu token tanpa spasi
    case "$1" in ''|*[[:space:]]*) err "$2 must not be empty/contain spaces: $1" ;; esac
}
valid_onoff() { # <nilai> <label>
    case "$1" in on|off) ;; *) err "$2 must be on|off: $1" ;; esac
}
valid_ipv4() { # <nilai> <label> — 4 oktet 0..255
    _v="$1"; _l="$2"
    case "$_v" in *:*|*[!0-9.]*) err "$_l must be an IPv4 address: $_v" ;; esac
    _o1=$(echo "$_v" | cut -d. -f1); _o2=$(echo "$_v" | cut -d. -f2)
    _o3=$(echo "$_v" | cut -d. -f3); _o4=$(echo "$_v" | cut -d. -f4)
    [ "$(echo "$_v" | awk -F. '{print NF}')" = "4" ] || err "$_l must be an IPv4 address (4 octet): $_v"
    for _o in "$_o1" "$_o2" "$_o3" "$_o4"; do
        case "$_o" in ''|*[!0-9]*) err "$_l must be an IPv4 address: $_v" ;; esac
        [ "$_o" -le 255 ] 2>/dev/null || err "$_l must be an IPv4 address (octet 0..255): $_v"
    done
}
valid_ipv6() { # <nilai> <label> — IPv6, '::' maks sekali, grup 1-4 hex
    _v="$1"; _l="$2"
    case "$_v" in *:*) ;; *) err "$_l must be an IPv6 address: $_v" ;; esac
    case "$_v" in *[!0-9A-Fa-f:.]*) err "$_l must be an IPv6 address (invalid character): $_v" ;; esac
    case "$_v" in *[!:]:) err "$_l must be an IPv6 address (':' tunggal at the end): $_v" ;; esac
    case "$_v" in :[!:]*) err "$_l must be an IPv6 address (':' at the start without '::'): $_v" ;; esac
    _t=${_v#*::}
    case "$_t" in *::*) err "$_l must be an IPv6 address ('::' only allowed sekali): $_v" ;; esac
    _dc=0; case "$_v" in *::*) _dc=1 ;; esac
    _ng=0; _r="$_v"
    case "$_r" in *.*)
        _tail=${_r##*:}
        valid_ipv4 "$_tail" "$_l"
        _r=${_r%:*}
        _ng=2 ;;
    esac
    while [ -n "$_r" ]; do
        case "$_r" in *:*) _g=${_r%%:*}; _r=${_r#*:} ;; *) _g="$_r"; _r="" ;; esac
        [ -z "$_g" ] && continue
        case "$_g" in ?|??|???|????) ;; *) err "$_l must be an IPv6 address (group 1-4 digits hex): $_v" ;; esac
        _ng=$((_ng + 1))
    done
    if [ "$_dc" = "1" ]; then
        [ "$_ng" -le 7 ] 2>/dev/null || err "$_l must be an IPv6 address (too many group for '::'): $_v"
    else
        [ "$_ng" -eq 8 ] 2>/dev/null || err "$_l must be an IPv6 address (without '::' must be 8 group): $_v"
    fi
}
valid_prefix() { # <nilai> <label> — CIDR IPv4
    _v="$1"; _l="$2"
    case "$_v" in */*) ;; *) err "$_l must be a prefix CIDR: $_v" ;; esac
    _ip=${_v%/*}; _len=${_v#*/}
    valid_ipv4 "$_ip" "$_l"
    case "$_len" in ''|*[!0-9]*) err "$_l prefix length must be a number: $_v" ;; esac
    [ "$_len" -le 32 ] 2>/dev/null || err "$_l prefix length must be 0..32: $_v"
}
valid_time() { # <nilai> <label> — waktu BIRD: angka + satuan opsional ms|us|s|m|h|d
    _v="$1"; _l="$2"
    _n="$_v"
    case "$_n" in *ms|*us) _n=${_n%??} ;; *s|*m|*h|*d) _n=${_n%?} ;; esac
    case "$_n" in ''|*[!0-9.]*) err "$_l must be time BIRD (e.g. 5, 5s, 500ms, 1.5s): $_v" ;; esac
    case "$_n" in *.*.*) err "$_l must be time BIRD (one checkpoint decimal just): $_v" ;; esac
    case "$_n" in .|*.) err "$_l must be time BIRD: $_v" ;; esac
}
valid_class_list() { # <csv> <daftar-diizinkan-csv> <label>
    _rest="$1"
    while [ -n "$_rest" ]; do
        case "$_rest" in *,*) _one=${_rest%%,*}; _rest=${_rest#*,} ;; *) _one="$_rest"; _rest="" ;; esac
        case ",$2," in *",$_one,"*) ;; *) err "$3 unknown kelas: $_one (allowed: $2)" ;; esac
    done
}
valid_debug_spec() { # <SPEC> <daftar-kelas> <label> — all|off|daftar-koma
    case "$1" in all|off) return 0 ;; esac
    valid_class_list "$1" "$2" "$3"
}
debug_spec_to_bird() { # <SPEC> -> "all" | "off" | "{ a, b }"
    case "$1" in all|off) printf '%s' "$1"; return 0 ;; esac
    printf '{ %s }' "$(printf '%s' "$1" | sed 's/,/, /g')"
}
class_suffix() { # <all|classes CSV|kosong> -> "" | " all" | " { a, b }"
    case "$1" in
        '') printf '' ;;
        all) printf ' all' ;;
        classes) printf ' { %s }' "$(printf '%s' "$2" | sed 's/,/, /g')" ;;
    esac
}
valid_nettype() { # <nettype> <label>
    case "$1" in ipv4|ipv6|ipv6-sadr|vpn4|vpn6|roa4|roa6|aspa|flow4|flow6|mpls) ;; *)
        err "$2 must be ipv4|ipv6|ipv6-sadr|vpn4|vpn6|roa4|roa6|aspa|flow4|flow6|mpls: $1" ;;
    esac
}
nettype_to_bird() { # ipv6-sadr -> "ipv6 sadr", lainnya apa adanya
    case "$1" in ipv6-sadr) printf 'ipv6 sadr' ;; *) printf '%s' "$1" ;; esac
}
valid_timeformat() { # <FORMAT> <label> — shorthand atau strftime mengandung '%'
    case "$1" in
        'iso long'|'iso long ms'|'iso long us'|'iso short'|'iso short ms'|'iso short us') return 0 ;;
    esac
    case "$1" in *%*) return 0 ;; esac
    err "$2 must be shorthand (iso long|iso long ms|iso long us|iso short|iso short ms|iso short us) or a strftime format containing '%': $1"
}
table_exists() { grep -q "^table [^ ]* $1\$" "$CONF" 2>/dev/null; }
table_nettype() { grep "^table [^ ]* $1\$" "$CONF" 2>/dev/null | head -1 | awk '{print $2}'; }
template_exists() { grep -q "^template $1 $2\( \|$\)" "$CONF" 2>/dev/null; }

# bird_ident <nama> — ubah nama menjadi identifier BIRD yang valid.
bird_ident() {
    printf '%s' "$1" | tr -c 'A-Za-z0-9_' '_'
}

# --- include ---
cmd_include_add() { # include-add <FILE>
    [ -n "$1" ] || err "include requires FILE"
    case "$1" in *\"*|*\;*) err "include FILE tidak boleh mengandung '\"' or ';': $1" ;; esac
    valid_nospace "$1" "include"
    append_once "include $1"
    echo "include $1 added"
}
cmd_include_del() {
    [ -n "$1" ] || err "include-del requires FILE"
    dellines "^include $1\$"
    echo "include $1 deleted"
}

# --- cli socket (B7, Bab 4.2: BC6/BC7) ---
# Intent: `cli <PATH>` atau `cli <PATH> restrict`; generate menulis
# `cli "<PATH>";` atau `cli "<PATH>" { restrict; };`.
cmd_cli_add() { # cli-add <PATH> [restrict]
    [ -n "$1" ] || err "cli-add requires PATH socket"
    case "$1" in *\"*|*\;*) err "cli PATH tidak boleh mengandung '\"' or ';': $1" ;; esac
    valid_nospace "$1" "cli socket"
    case "${2:-}" in ''|restrict) ;; *) err "cli-add argument to-2 must be 'restrict': $2" ;; esac
    dellines "^cli $1\( restrict\)\?\$"
    if [ -n "${2:-}" ]; then append_once "cli $1 restrict"; else append_once "cli $1"; fi
    echo "cli socket $1 added${2:+ (restrict)}"
}
cmd_cli_del() { # cli-del <PATH>
    [ -n "$1" ] || err "cli-del requires PATH socket"
    dellines "^cli $1\( restrict\)\?\$"
    echo "cli socket $1 deleted"
}

# --- log ---
# log-add <DEST...> — bentuk:
#   file <PATH> [limit <N> backup <PATH>] [all|classes <CSV>]
#   syslog [name <NAME>] [all|classes <CSV>]
#   stderr [all|classes <CSV>]
#   udp <ADDR> [port <N>] [all|classes <CSV>]
cmd_log_add() {
    _dest="$1"; shift
    _line="log $_dest"
    case "$_dest" in
        file)
            [ -n "$1" ] || err "log file requires PATH"
            valid_nospace "$1" "log file"
            _line="$_line $1"; shift
            if [ "$1" = "limit" ]; then
                [ -n "$2" ] && [ "$3" = "backup" ] && [ -n "$4" ] || err "log file limit requires: limit <N> backup <PATH>"
                valid_uint "$2" "log file limit"
                valid_nospace "$4" "log file backup"
                _line="$_line limit $2 backup $4"; shift 4
            fi
            ;;
        syslog)
            if [ "$1" = "name" ]; then
                [ -n "$2" ] || err "log syslog name requires name"
                valid_nospace "$2" "log syslog name"
                _line="$_line name $2"; shift 2
            fi
            ;;
        stderr) ;;
        udp)
            [ -n "$1" ] || err "log udp requires ADDR"
            case "$1" in *:*) valid_ipv6 "$1" "log udp" ;; *) valid_ipv4 "$1" "log udp" ;; esac
            _line="$_line $1"; shift
            if [ "$1" = "port" ]; then
                [ -n "$2" ] || err "log udp port requires number"
                valid_port "$2" "log udp port"
                _line="$_line port $2"; shift 2
            fi
            ;;
        *) err "log dest must be file|syslog|stderr|udp: $_dest" ;;
    esac
    case "$1" in
        all) _line="$_line all"; shift ;;
        classes)
            [ -n "$2" ] || err "log classes requires list kelas (info,warning,error,fatal,debug,trace,remote,auth,bug)"
            valid_class_list "$2" "info,warning,error,fatal,debug,trace,remote,auth,bug" "log"
            _line="$_line classes $2"; shift 2
            ;;
        '') ;;
        *) err "log end lines must be all or classes <list>: $1" ;;
    esac
    [ -z "$1" ] || err "log: extra arguments: $*"
    append_once "$_line"
    echo "$_line added"
}
cmd_log_del() { # log-del <DEST...> — hapus semua baris log ke destinasi itu
    _dest="$1"; shift
    case "$_dest" in
        file) [ -n "$1" ] || err "log-del file requires PATH"; dellines "^log file $1\( \|$\)" ;;
        syslog) dellines "^log syslog\( \|$\)" ;;
        stderr) dellines "^log stderr\( \|$\)" ;;
        udp) [ -n "$1" ] || err "log-del udp requires ADDR"; dellines "^log udp $1\( \|$\)" ;;
        *) err "log-del dest must be file|syslog|stderr|udp: $_dest" ;;
    esac
    echo "log $_dest deleted"
}

# --- debug ---
cmd_debug_set() { # debug-set protocols|channels|tables <SPEC>
    _kind="$1"; _spec="$2"
    [ -n "$_kind" ] && [ -n "$_spec" ] || err "debug-set requires KIND + SPEC (all|off|kelas,...)"
    case "$_kind" in
        protocols) valid_debug_spec "$_spec" "states,routes,filters,interfaces,events,packets" "debug protocols" ;;
        channels) valid_debug_spec "$_spec" "states,routes,filters,events" "debug channels" ;;
        tables) valid_debug_spec "$_spec" "states,routes,filters" "debug tables" ;;
        *) err "debug-set KIND must be protocols|channels|tables: $_kind" ;;
    esac
    upsert "^debug $_kind " "debug $_kind $_spec"
    echo "debug $_kind $_spec"
}
cmd_debug_del() {
    case "$1" in protocols|channels|tables) ;; *) err "debug-del KIND must be protocols|channels|tables: $1" ;; esac
    dellines "^debug $1 "
    echo "debug $1 deleted (default BIRD off)"
}
cmd_debug_commands_set() { # debug-commands-set <N>
    [ -n "$1" ] || err "debug-commands-set requires a number"
    valid_uint "$1" "debug commands"
    upsert '^debug commands ' "debug commands $1"
    echo "debug commands $1"
}
cmd_debug_commands_del() { dellines '^debug commands '; echo "debug commands deleted (default BIRD 0)"; }
cmd_debug_latency_set() { # debug-latency-set <on|off>
    [ -n "$1" ] || err "debug-latency-set requires on|off"
    valid_onoff "$1" "debug latency"
    upsert '^debug latency ' "debug latency $1"
    echo "debug latency $1"
}
cmd_debug_latency_del() { dellines '^debug latency '; echo "debug latency deleted (default BIRD off)"; }
cmd_debug_latency_limit_set() { # debug-latency-limit-set <TIME>
    [ -n "$1" ] || err "debug-latency-limit-set requires time"
    valid_time "$1" "debug latency limit"
    upsert '^debug latency limit ' "debug latency limit $1"
    echo "debug latency limit $1"
}
cmd_debug_latency_limit_del() { dellines '^debug latency limit '; echo "debug latency limit deleted (default BIRD 1 s)"; }

# --- watchdog ---
cmd_watchdog_warning_set() {
    [ -n "$1" ] || err "watchdog-warning-set requires time"
    valid_time "$1" "watchdog warning"
    upsert '^watchdog warning ' "watchdog warning $1"
    echo "watchdog warning $1"
}
cmd_watchdog_warning_del() { dellines '^watchdog warning '; echo "watchdog warning deleted (default BIRD 5 s)"; }
cmd_watchdog_timeout_set() {
    [ -n "$1" ] || err "watchdog-timeout-set requires time (0 = disabled)"
    valid_time "$1" "watchdog timeout"
    upsert '^watchdog timeout ' "watchdog timeout $1"
    echo "watchdog timeout $1"
}
cmd_watchdog_timeout_del() { dellines '^watchdog timeout '; echo "watchdog timeout deleted (default BIRD disabled)"; }

# --- mrtdump ---
cmd_mrtdump_file_set() {
    [ -n "$1" ] || err "mrtdump-file-set requires PATH"
    valid_nospace "$1" "mrtdump file"
    upsert '^mrtdump file ' "mrtdump file $1"
    echo "mrtdump file $1"
}
cmd_mrtdump_file_del() { dellines '^mrtdump file '; echo "mrtdump file deleted"; }
cmd_mrtdump_protocols_set() {
    [ -n "$1" ] || err "mrtdump-protocols-set requires SPEC (all|off|states|messages,...)"
    valid_debug_spec "$1" "states,messages" "mrtdump protocols"
    upsert '^mrtdump protocols ' "mrtdump protocols $1"
    echo "mrtdump protocols $1"
}
cmd_mrtdump_protocols_del() { dellines '^mrtdump protocols '; echo "mrtdump protocols deleted (default BIRD off)"; }

# --- hostname / graceful restart wait / timeformat / router-id-from ---
cmd_hostname_set() {
    [ -n "$1" ] || err "hostname-set requires name"
    case "$1" in *\"*|*\;*) err "hostname tidak boleh mengandung '\"' or ';': $1" ;; esac
    valid_nospace "$1" "hostname"
    upsert '^hostname ' "hostname $1"
    echo "hostname BIRD $1 (different from hostname system)"
}
cmd_hostname_del() { dellines '^hostname '; echo "hostname BIRD deleted (default uname -n)"; }
cmd_gr_wait_set() {
    [ -n "$1" ] || err "graceful-restart-wait-set requires seconds"
    valid_uint "$1" "graceful restart wait"
    upsert '^graceful-restart wait ' "graceful-restart wait $1"
    echo "graceful restart wait $1"
}
cmd_gr_wait_del() { dellines '^graceful-restart wait '; echo "graceful restart wait deleted (default BIRD 240)"; }

# --- graceful restart recovery (flag -R saat bird start; Bab 2.4-2; B14) ---
# Intent `graceful-restart recovery on|off` di bird-global.conf; setter
# LANGSUNG menerapkan ke rc.conf via sysrc bird_flags (bukan config
# BIRD — tidak ada langkah commit untuknya; intent adalah source of truth
# dan sysrc disinkronkan saat set). TIDAK perlu patch rc script bird:
# rc.subr FreeBSD SUDAH meneruskan ${bird_flags} otomatis ke daemon
# (terbukti live B14: ps menunjukkan `bird -R ...` sekali dengan rc
# script port asli; patch command_args malah menduplikasi -R). Tanpa
# sysrc (mock/Linux) hanya intent yang ditulis + catatan ke stderr.
apply_bird_flags() { # <"-R"|""> — set/hapus bird_flags di rc.conf
    if command -v sysrc >/dev/null 2>&1; then
        if [ -n "$1" ]; then
            sysrc bird_flags="$1" >/dev/null || err "sysrc bird_flags failed"
        else
            sysrc -x bird_flags >/dev/null 2>&1 || true
        fi
    else
        echo "(sysrc does not exist in this host — bird_flags not applied; intent still saved)" >&2
    fi
}
cmd_gr_recovery_set() { # graceful-restart-recovery-set on|off
    [ -n "$1" ] || err "graceful-restart-recovery-set requires on|off"
    case "$1" in
        on) upsert '^graceful-restart recovery ' "graceful-restart recovery on"
            apply_bird_flags "-R"
            echo "graceful restart recovery ON (bird start next use flag -R)" ;;
        off) upsert '^graceful-restart recovery ' "graceful-restart recovery off"
            apply_bird_flags ""
            echo "graceful restart recovery OFF (bird start without -R)" ;;
        *) err "graceful-restart recovery must be on|off: $1" ;;
    esac
}
cmd_gr_recovery_del() {
    dellines '^graceful-restart recovery '
    apply_bird_flags ""
    echo "graceful restart recovery deleted (default OFF — bird start without -R)"
}
cmd_timeformat_set() { # timeformat-set <KIND> <FORMAT...> [limit <N> <FORMAT2...>]
    _kind="$1"; shift
    case "$_kind" in route|protocol|base|log) ;; *) err "timeformat KIND must be route|protocol|base|log: $_kind" ;; esac
    [ -n "$1" ] || err "timeformat-set requires FORMAT"
    _fmt=""; _lim=""; _fmt2=""
    while [ -n "$1" ]; do
        if [ "$1" = "limit" ]; then
            shift
            [ -n "$1" ] || err "timeformat limit requires seconds"
            valid_uint "$1" "timeformat limit"
            _lim="$1"; shift
            _fmt2="$*"
            break
        fi
        _fmt="${_fmt:+$_fmt }$1"; shift
    done
    case "$_fmt" in *\"*) err "timeformat FORMAT tidak boleh mengandung '\"': $_fmt" ;; esac
    valid_timeformat "$_fmt" "timeformat $_kind"
    if [ -n "$_lim" ]; then
        [ -n "$_fmt2" ] || err "timeformat limit requires FORMAT2 after seconds"
        case "$_fmt2" in *\"*) err "timeformat FORMAT2 tidak boleh mengandung '\"': $_fmt2" ;; esac
        valid_timeformat "$_fmt2" "timeformat $_kind (limit)"
        upsert "^timeformat $_kind " "timeformat $_kind $_fmt limit $_lim $_fmt2"
    else
        upsert "^timeformat $_kind " "timeformat $_kind $_fmt"
    fi
    echo "timeformat $_kind $_fmt${_lim:+ limit $_lim $_fmt2}"
}
cmd_timeformat_del() {
    case "$1" in route|protocol|base|log) ;; *) err "timeformat-del KIND must be route|protocol|base|log: $1" ;; esac
    dellines "^timeformat $1 "
    echo "timeformat $1 deleted (default BIRD iso short ms / iso long ms)"
}
cmd_router_id_from_set() { # router-id-from-set <POLA...> — mask/prefix/'-' exclude
    [ -n "$1" ] || err "router-id-from-set requires pattern (e.g. \"eth*\" 192.168.0.0/16)"
    _pat="$*"
    case "$_pat" in *\;*) err "router-id-from pattern must not contain ';': $_pat" ;; esac
    for _tok in $_pat; do
        _t="$_tok"
        case "$_t" in -*) _t=${_t#-} ;; esac
        case "$_t" in
            '') ;; # token '-' saja
            *\"*) _t=$(printf '%s' "$_t" | tr -d '"') ;;
        esac
        [ -z "$_t" ] && continue
        case "$_t" in */*)
            valid_prefix "$_t" "router-id-from" ;;
            *)
            case "$_t" in *[!A-Za-z0-9_*?.-]*) err "invalid router-id-from token (mask/prefix): $_tok" ;; esac ;;
        esac
    done
    upsert '^router-id-from ' "router-id-from $_pat"
    echo "router id from $_pat"
}
cmd_router_id_from_del() { dellines '^router-id-from '; echo "router-id-from deleted"; }

# --- B8: validator define tambahan (Bab 5.2) ---
_g_valid_bytestring() { # <nilai> <label> — bytestring
    _gv="$1"; _gl="$2"
    case "$_gv" in
        from_hex\(\"*\"\))
            _gh=$(printf '%s' "$_gv" | sed 's/^from_hex("//; s/")$//')
            case "$_gh" in ''|*[!0-9a-fA-F.:-]*) err "$_gl from_hex: fill must be digit hex + separator . : - : $_gv" ;; esac
            case "$_gh" in *[0-9a-fA-F]*) ;; *) err "$_gl from_hex: requires at least 1 digit hex: $_gv" ;; esac ;;
        'hex:'*)
            _gh=${_gv#hex:}
            case "$_gh" in ''|*[!0-9a-fA-F:]*) err "$_gl bytehex string: must be byte hex separated ':' (e.g. hex:0e:10:20): $_gv" ;; esac ;;
        *)
            case "$_gv" in *[!0-9a-fA-F]*) err "$_gl bytestring without prefix hex: must hex string (without spaces): $_gv" ;; esac
            _gn=${#_gv}
            [ $(( _gn % 2 )) -eq 0 ] || err "$_gl bytestring without prefix hex: number digit must be even: $_gv"
            [ "$_gn" -ge 32 ] || err "$_gl bytestring without hex prefix: must be >= 16 bytes (32 hex digits); short ones must have a hex: prefix: $_gv" ;;
    esac
}
_g_valid_rd() { # <nilai> <label> — RD: ASN:u32 | ASN4:u16 | IP:u32
    _gv="$1"; _gl="$2"
    case "$_gv" in *:*) ;; *) err "$_gl must be an RD (ASN:u32 | ASN4:u16 | IP:u32): $_gv" ;; esac
    _gr1=${_gv%%:*}; _gr2=${_gv#*:}
    case "$_gr2" in *:*|''|*[!0-9]*) err "$_gl RD section second must be a number: $_gv" ;; esac
    case "$_gr1" in *.*)
        valid_ipv4 "$_gr1" "$_gl (RD IP)"
        [ "$_gr2" -le 65535 ] 2>/dev/null || err "$_gl RD IP:u32 form requires u32 0..65535: $_gv" ;;
        *)
        case "$_gr1" in ''|*[!0-9]*) err "$_gl RD ASN must be a number: $_gv" ;; esac
        [ "$_gr1" -le 4294967295 ] 2>/dev/null || err "$_gl RD ASN must be 0..4294967295: $_gv"
        [ "$_gr2" -le 4294967295 ] 2>/dev/null || err "$_gl RD section second must be 0..4294967295: $_gv"
        { [ "$_gr1" -le 65535 ] 2>/dev/null || [ "$_gr2" -le 65535 ] 2>/dev/null; } || err "$_gl RD requires form ASN:u32 (ASN 0..65535) or ASN4:u16 (u16 0..65535): $_gv" ;;
    esac
}
_g_valid_ec() { # <nilai> <label> — EC (rt|ro, A, B)
    _gv="$1"; _gl="$2"
    case "$_gv" in '('*')') ;; *) err "$_gl must be EC (rt|ro, A, B): $_gv" ;; esac
    _ge=${_gv#(}; _ge=${_ge%)}
    case "$_ge" in *,*,*) ;; *) err "$_gl EC must be exactly 3 component: $_gv" ;; esac
    _gk=${_ge%%,*}; _grest=${_ge#*,}
    case "$_gk" in rt|ro) ;; *) err "$_gl EC type must be rt|ro: $_gv" ;; esac
    _ga=${_grest%%,*}; _gb=${_grest#*,}
    case "$_gb" in *,*) err "$_gl EC must be exactly 3 component: $_gv" ;; esac
    case "$_ga" in ''|*[!0-9]*) err "$_gl EC A must be a number: $_gv" ;; esac
    case "$_gb" in ''|*[!0-9]*) err "$_gl EC B must be a number: $_gv" ;; esac
    [ "$_ga" -le 4294967295 ] 2>/dev/null || err "$_gl EC A must be 0..4294967295: $_gv"
    [ "$_gb" -le 4294967295 ] 2>/dev/null || err "$_gl EC B must be 0..4294967295: $_gv"
    { [ "$_ga" -le 65535 ] 2>/dev/null || [ "$_gb" -le 65535 ] 2>/dev/null; } || err "$_gl EC requires form (rt|ro, ASN16, u32) or (rt|ro, ASN32, u16): $_gv"
}
_g_valid_lc() { # <nilai> <label> — LC (A,B,C): A 0..4294967295, B/C 0..65535
    _gv="$1"; _gl="$2"
    case "$_gv" in '('*')') ;; *) err "$_gl must be LC (A,B,C): $_gv" ;; esac
    _ge=${_gv#(}; _ge=${_ge%)}
    case "$_ge" in *,*,*) ;; *) err "$_gl LC must be exactly 3 component: $_gv" ;; esac
    _ga=${_ge%%,*}; _gr=${_ge#*,}; _gb=${_gr%%,*}; _gc=${_gr#*,}
    case "$_gc" in *,*) err "$_gl LC must be exactly 3 component: $_gv" ;; esac
    case "$_ga" in ''|*[!0-9]*) err "$_gl LC A must be a number: $_gv" ;; esac
    case "$_gb" in ''|*[!0-9]*) err "$_gl LC B must be a number: $_gv" ;; esac
    case "$_gc" in ''|*[!0-9]*) err "$_gl LC C must be a number: $_gv" ;; esac
    [ "$_ga" -le 4294967295 ] 2>/dev/null || err "$_gl LC A must be 0..4294967295: $_gv"
    [ "$_gb" -le 65535 ] 2>/dev/null || err "$_gl LC B must be 0..65535: $_gv"
    [ "$_gc" -le 65535 ] 2>/dev/null || err "$_gl LC C must be 0..65535: $_gv"
}
_g_valid_int_expr() { # <dalam-kurung> <label> — ekspresi int (2+1), nama harus define terdaftar
    _gi="$1"; _gl="$2"
    [ -n "$_gi" ] || err "$_gl expression int empty: ()"
    _gnp=$(printf '%s' "$_gi" | tr -d '()')
    case "$_gnp" in *[!0-9A-Za-z_+*/.-]*) err "$_gl int expression contains an invalid character: ($_gi)" ;; esac
    _go=$(printf '%s' "$_gi" | tr -cd '(' | wc -c); _gc2=$(printf '%s' "$_gi" | tr -cd ')' | wc -c)
    [ "$_go" = "$_gc2" ] || err "$_gl expression int kurung unbalanced: ($_gi)"
    printf '%s' "$_gi" | tr -cs 'A-Za-z0-9_' '\n' | while IFS= read -r _gw; do
        case "$_gw" in ''|*[!0-9]*) ;; *) continue ;; esac
        case "$_gw" in *[!A-Za-z0-9_]*) err "$_gl invalid word in int expression: $_gw" ;; esac
        grep -q "^define $_gw " "$CONF" 2>/dev/null || [ "$_gw" = "true" ] || [ "$_gw" = "false" ] || err "$_gl expression int uses name '$_gw' that not defined yet (define $_gw first)"
    done || exit 33
}

# --- define / attribute ---
cmd_define_add() { # define-add <NAMA> <EKSPRESI>
    [ -n "$1" ] && [ -n "$2" ] || err "define-add requires name + expression"
    valid_name "$1" "define"
    _e="$2"
    _g_is_int=0
    case "$_e" in
        ''|*\;*) err "define expression must not be empty/contain ';': $_e" ;;
    esac
    case "$_e" in
        *[!0-9]*) ;; # bukan int murni — lanjut ke bentuk lain
        *) # digit murni: int bila muat u32 (<=10 digit); string digit yang
           # lebih panjang jatuh ke bawah sebagai kandidat bytestring
           if [ "${#_e}" -le 10 ]; then valid_u32 "$_e" "define"; _g_is_int=1; fi ;;
    esac
    case "$_e" in
        'from_hex("*")') _g_valid_bytestring "$_e" "define" ;;
        'hex:'*) _g_valid_bytestring "$_e" "define" ;;
        '('*')')
            # Bentuk berkurung — urutan penting: EC dulu (mengandung koma),
            # lalu LC (2 koma), pair (1 koma), terakhir ekspresi int.
            _g_inner=${_e#(}; _g_inner=${_g_inner%)}
            case "$_g_inner" in
                rt,*|ro,*) _g_valid_ec "$_e" "define" ;;
                *,*,*) _g_valid_lc "$_e" "define" ;;
                *,*)
                    _pa=${_g_inner%%,*}; _a=${_pa}; _n=${_g_inner#*,}
                    case "$_a" in ''|*[!0-9]*) err "define pair AS must be a number: $_e" ;; esac
                    case "$_n" in ''|*[!0-9]*) err "define pair NN must be a number: $_e" ;; esac
                    [ "$_a" -le 65535 ] 2>/dev/null || err "define pair AS must be 0..65535: $_e"
                    [ "$_n" -le 65535 ] 2>/dev/null || err "define pair NN must be 0..65535: $_e"
                    ;;
                *) _g_valid_int_expr "$_g_inner" "define" ;;
            esac
            ;;
        \"*\") ;; # string ber-quote
        */*) valid_prefix "$_e" "define" ;;
        true|false|on|off) ;;
        *:*)
            case "$_e" in *:*:*) err "define EXPRESSION must be int | (AA,NN) | (A,B,C) | (rt|ro,A,B) | RD | quad | bytestring | (int-expression) | \"text\" | CIDR prefix | true|false|on|off: $_e" ;; esac
            _g_valid_rd "$_e" "define" ;;
        *.*)
            case "$_e" in *[!0-9.]*) err "define EXPRESSION must be int | (AA,NN) | (A,B,C) | (rt|ro,A,B) | RD | quad | bytestring | (int-expression) | \"text\" | CIDR prefix | true|false|on|off: $_e" ;; esac
            valid_ipv4 "$_e" "define (quad)" ;;
        *)
            # Sisa: int murni (sudah divalidasi) atau bytestring hex tanpa
            # prefix (huruf a-f, >=32 digit genap).
            [ "$_g_is_int" = "1" ] && : || {
                case "$_e" in *[!0-9a-fA-F]*) err "define EXPRESSION must be int | (AA,NN) | (A,B,C) | (rt|ro,A,B) | RD | quad | bytestring | (int-expression) | \"text\" | CIDR prefix | true|false|on|off: $_e" ;; esac
                _g_valid_bytestring "$_e" "define"
            } ;;
    esac
    if [ -f "$BGP_CONF" ] && grep -q "^define-int $1 " "$BGP_CONF" 2>/dev/null; then
        err "define $1 already exists as define-int in bgp.conf (B5) — delete first one of them"
    fi
    upsert "^define $1 " "define $1 $_e"
    echo "define $1 = $_e"
}
cmd_define_del() {
    [ -n "$1" ] || err "define-del requires name"
    dellines "^define $1 "
    echo "define $1 deleted"
}
cmd_attribute_add() { # attribute-add <TIPE> <NAMA>
    [ -n "$1" ] && [ -n "$2" ] || err "attribute-add requires type + name"
    case "$1" in int|string|ip|quad|bytestring|bgppath|clist|eclist|lclist) ;;
        *) err "attribute type must be int|string|ip|quad|bytestring|bgppath|clist|eclist|lclist: $1" ;;
    esac
    valid_name "$2" "attribute"
    if [ -f "$BGP_CONF" ] && grep -q "^attribute-int $2\$" "$BGP_CONF" 2>/dev/null; then
        err "attribute $2 already exists as attribute-int in bgp.conf (B5) — delete first one of them"
    fi
    upsert "^attribute [^ ]* $2\$" "attribute $1 $2"
    echo "attribute $1 $2"
}
cmd_attribute_del() {
    [ -n "$1" ] || err "attribute-del requires name"
    dellines "^attribute [^ ]* $1\$"
    echo "attribute $1 deleted"
}

# --- table ---
cmd_table_add() { # table-add <NETTYPE> <NAMA>
    [ -n "$1" ] && [ -n "$2" ] || err "table-add requires NETTYPE + name"
    valid_nettype "$1" "table"
    valid_symbol "$2" "table"
    case "$2" in ipv4|ipv6|ipv6-sadr|vpn4|vpn6|roa4|roa6|aspa|flow4|flow6|mpls)
        err "table name must not same with keyword nettype: $2" ;;
    esac
    if table_exists "$2"; then
        _old=$(table_nettype "$2")
        [ "$_old" = "$1" ] || err "table $2 already exists as $_old (table name unique across nettype)"
        echo "table $1 $2 already exists"
        return 0
    fi
    touch_conf
    printf 'table %s %s\n' "$1" "$2" >> "$CONF"
    chmod 600 "$CONF" 2>/dev/null || true
    echo "table $1 $2 added"
}
cmd_table_del() { # table-del <NAMA> — hapus definisi + semua opsinya
    [ -n "$1" ] || err "table-del requires name"
    dellines "^table [^ ]* $1\$"
    dellines "^table-opt $1 "
    echo "table $1 deleted"
}
cmd_table_set() { # table-set <NAMA> <FIELD> <NILAI>
    [ -n "$1" ] && [ -n "$2" ] && [ -n "$3" ] || err "table-set requires name FIELD value"
    case "$1" in
        master4|master6)
            # B.6: tabel master BIRD selalu ada (built-in) — table-set
            # boleh langsung. Redefine implisit ke intent (`table ipv4
            # master4` / `table ipv6 master6`) agar emitter + guard
            # mengenalinya; bentuk telanjang `table master4 {...}` DITOLAK
            # bird -p ("unexpected TABLE") — wajib prefix nettype.
            if ! table_exists "$1"; then
                touch_conf
                case "$1" in
                    master4) printf 'table ipv4 master4\n' >> "$CONF" ;;
                    master6) printf 'table ipv6 master6\n' >> "$CONF" ;;
                esac
                chmod 600 "$CONF" 2>/dev/null || true
            fi ;;
        *)
            table_exists "$1" || err "table-set: table $1 not defined yet (table-add first)" ;;
    esac
    case "$2" in
        sorted|trie)
            valid_onoff "$3" "table $2"
            if [ "$2" = "trie" ]; then
                # BIRD 2.20: trie hanya untuk tabel prefix (ipv4/ipv6/ipv6-sadr);
                # flow4/flow6/mpls menolak ("Trie option not supported").
                _nt=$(grep "^table [^ ]* $1\$" "$CONF" 2>/dev/null | awk '{print $2}' | head -1)
                case "$_nt" in flow4|flow6|mpls) err "table $1: trie not supported for $_nt table (BIRD 2.20: only ipv4/ipv6/ipv6-sadr)" ;; esac
            fi
            ;;
        debug)
            valid_debug_spec "$3" "states,routes,filters" "table debug"
            ;;
        min-settle-time|max-settle-time)
            valid_time "$3" "table $2"
            ;;
        gc-threshold)
            valid_uint "$3" "table gc-threshold"
            ;;
        gc-period)
            valid_time "$3" "table gc-period"
            ;;
        *) err "table-set FIELD must be sorted|trie|debug|min-settle-time|max-settle-time|gc-threshold|gc-period: $2" ;;
    esac
    upsert "^table-opt $1 $2 " "table-opt $1 $2 $3"
    echo "table $1 $2 $3"
}
cmd_table_unset() { # table-unset <NAMA> <FIELD>
    [ -n "$1" ] && [ -n "$2" ] || err "table-unset requires name FIELD"
    case "$2" in sorted|trie|debug|min-settle-time|max-settle-time|gc-threshold|gc-period) ;;
        *) err "table-unset FIELD must be sorted|trie|debug|min-settle-time|max-settle-time|gc-threshold|gc-period: $2" ;;
    esac
    dellines "^table-opt $1 $2 "
    echo "table $1 $2 deleted (default BIRD)"
}
cmd_show_tables() {
    touch_conf
    grep '^table ' "$CONF" 2>/dev/null | while read -r _ _nt _nm; do
        _opts=$(grep "^table-opt $_nm " "$CONF" 2>/dev/null | awk '{printf "%s=%s ", $3, $4}')
        printf '%s %s%s\n' "$_nt" "$_nm" "${_opts:+ [$_opts]}"
    done
}

# --- template ---
cmd_template_add() { # template-add <PROTO> <NAMA> [from <INDUK>]
    [ -n "$1" ] && [ -n "$2" ] || err "template-add requires PROTO + name"
    case "$1" in
        ospf) err "OSPF templates are not supported by BIRD (template + from not yet implemented for OSPF) — use a direct OSPF instance" ;;
        bgp|rip|static|direct|kernel|device|bfd|pipe) ;;
        *) err "template PROTO must be bgp|rip|static|direct|kernel|device|bfd|pipe: $1" ;;
    esac
    valid_symbol "$2" "template"
    _from=""
    if [ -n "$3" ]; then
        [ "$3" = "from" ] && [ -n "$4" ] || err "template-add form: template-add PROTO name [from INDUK]"
        [ "$4" = "$2" ] && err "template $2 must not from itself"
        valid_symbol "$4" "template from"
        _from=" from $4"
    fi
    [ -z "$5" ] || err "template-add: extra arguments: $5"
    _other=$(grep "^template [^ ]* $2 " "$CONF" 2>/dev/null | head -1 | awk '{print $2}')
    if [ -n "$_other" ] && [ "$_other" != "$1" ]; then
        err "template $2 already exists as template $_other (template name unique across protocol)"
    fi
    upsert "^template $1 $2 " "template $1 $2$_from"
    echo "template $1 $2$_from"
}
cmd_template_del() {
    [ -n "$1" ] && [ -n "$2" ] || err "template-del requires PROTO + name"
    dellines "^template $1 $2 "
    echo "template $1 $2 deleted"
}

# --- mpls ---
cmd_mpls_domain_add() { # mpls-domain-add <NAMA>
    [ -n "$1" ] || err "mpls-domain-add requires name"
    valid_symbol "$1" "mpls domain"
    append_once "mpls domain $1"
    echo "mpls domain $1 added (EKSPERIMENTAL)"
}
cmd_mpls_domain_del() {
    [ -n "$1" ] || err "mpls-domain-del requires name"
    dellines "^mpls domain $1\$"
    dellines "^mpls label-range $1 "
    echo "mpls domain $1 deleted (label-range inside it also deleted)"
}
cmd_mpls_label_range_add() { # mpls-label-range-add <DOMAIN> <RANGE> <START> <LENGTH>
    [ -n "$1" ] && [ -n "$2" ] && [ -n "$3" ] && [ -n "$4" ] || err "mpls-label-range-add requires DOMAIN RANGE START LENGTH"
    valid_symbol "$1" "mpls domain"
    valid_symbol "$2" "mpls label range"
    valid_uint "$3" "mpls label range start"
    valid_uint "$4" "mpls label range length"
    [ "$3" -ge 1 ] 2>/dev/null || err "mpls label range start must be >= 1 (0 is invalid): $3"
    [ "$4" -ge 1 ] 2>/dev/null || err "mpls label range length must be >= 1 (0 is invalid): $4"
    [ "$3" -le 1048575 ] 2>/dev/null || err "mpls label range start must be 0..1048575 (label 20-bit): $3"
    [ $(( $3 + $4 - 1 )) -le 1048575 ] 2>/dev/null || err "mpls label range start+length-1 must be <= 1048575 (label 20-bit): $3 + $4"
    grep -q "^mpls domain $1\$" "$CONF" 2>/dev/null || err "mpls label-range: domain $1 not defined yet (mpls-domain-add first)"
    upsert "^mpls label-range $1 $2 " "mpls label-range $1 $2 $3 $4"
    echo "mpls domain $1 label range $2 start $3 length $4 (EKSPERIMENTAL)"
}
cmd_mpls_label_range_del() {
    [ -n "$1" ] && [ -n "$2" ] || err "mpls-label-range-del requires DOMAIN RANGE"
    dellines "^mpls label-range $1 $2 "
    echo "mpls label-range $1 $2 deleted"
}

cmd_show() {
    touch_conf
    echo "--- bird-global.conf (intent) ---"
    cat "$CONF"
    echo "--- bird.d/global.conf (section, if any) ---"
    [ -f "$SECTION" ] && cat "$SECTION" || echo "(not yet generated)"
}

# --- generate: intent -> bird.d/global.conf (sintaks BIRD) ---
# BIRD 2.20: nilai TIME wajib bersatuan (s/ms/us) — angka polos ditolak
# ("unexpected ';', expecting S or MS or US"). Intent boleh polos (= detik);
# bird_time menormalisasi angka polos -> <n>s saat emit.
bird_time() { # <nilai> — normalisasi waktu BIRD
    case "$1" in
        *ms|*us|*s|*m|*h|*d) printf '%s' "$1" ;;
        *) printf '%ss' "$1" ;;
    esac
}
cmd_generate() {
    touch_conf
    # Guard lintas-file (intent bisa diedit tangan):
    # router-id (bgp.conf) vs router-id-from (di sini) = alternatif, tidak boleh bersamaan.
    if grep -q '^router-id-from ' "$CONF" 2>/dev/null && [ -f "$BGP_CONF" ] && grep -q '^router-id ' "$BGP_CONF" 2>/dev/null; then
        err "router-id-from cannot be used together with router-id in bgp.conf (both are alternative router-id determinants — delete one of them)"
    fi
    # define / attribute tidak boleh duplikat dengan define-int / attribute-int (B5, bgp.conf).
    for _dn in $(grep '^define ' "$CONF" 2>/dev/null | awk '{print $2}'); do
        if [ -f "$BGP_CONF" ] && grep -q "^define-int $_dn " "$BGP_CONF" 2>/dev/null; then
            err "define $_dn already exists as define-int in bgp.conf — delete first one of them"
        fi
    done
    for _an in $(grep '^attribute ' "$CONF" 2>/dev/null | awk '{print $3}'); do
        if [ -f "$BGP_CONF" ] && grep -q "^attribute-int $_an\$" "$BGP_CONF" 2>/dev/null; then
            err "attribute $_an already exists as attribute-int in bgp.conf — delete first one of them"
        fi
    done
    # Nama tabel unik lintas nettype (tambah tangan bisa menduplikasi).
    _dup=$(grep '^table ' "$CONF" 2>/dev/null | awk '{print $3}' | sort | uniq -d | head -1)
    [ -n "$_dup" ] && err "table $_dup defined more from sekali (table name unique across nettype)"
    # table-opt wajib merujuk tabel yang ada.
    for _on in $(grep '^table-opt ' "$CONF" 2>/dev/null | awk '{print $2}' | sort -u); do
        table_exists "$_on" || err "table-opt merujuk table that does not exist: $_on"
    done
    # template from wajib merujuk template yang sama PROTO-nya.
    while read -r _ _tp _tn _f _fp; do
        [ "$_f" = "from" ] || continue
        [ "$_fp" = "$_tn" ] && err "template $_tn must not from itself"
        template_exists "$_tp" "$_fp" || err "template $_tp $_tn from $_fp: template induk $_fp no (template-add $_tp $_fp first)"
    done <<EOF
$(grep '^template ' "$CONF" 2>/dev/null)
EOF
    mkdir -p "$SECTION_DIR" 2>/dev/null || die "cannot mkdir $SECTION_DIR"
    _tmp="$SECTION.tmp.$$"
    {
        echo "# global.conf - generated by titian-global.sh, do not edit by hand"
        # --- include ---
        _inc=$(grep '^include ' "$CONF" 2>/dev/null | sed 's/^include \(.*\)/include "\1";/')
        [ -n "$_inc" ] && { printf '%s\n' "$_inc"; echo ""; }
        # --- cli sockets (B7, Bab 4.2) ---
        while read -r _ _p _r; do
            case "$_r" in restrict) echo "cli \"$_p\" { restrict; };" ;; *) echo "cli \"$_p\";" ;; esac
        done <<EOF
$(grep '^cli ' "$CONF" 2>/dev/null)
EOF
        # --- log ---
        _log_done=0
        while read -r _ _dest _rest; do
            case "$_dest" in
                file)
                    _p=${_rest%% *}; _r=${_rest#* }
                    [ "$_p" = "$_rest" ] && _r=""
                    _out="log \"$_p\""
                    case "$_r" in limit\ *)
                        _r2=${_r#limit }; _lim=${_r2%% *}; _r3=${_r2#* }
                        _bakfull=${_r3#backup }; _bak=${_bakfull%% *}
                        case "$_bakfull" in *' '*) _r=${_bakfull#* } ;; *) _r="" ;; esac
                        # BIRD 2.20: log file rotation positional, TANPA kata kunci
                        # `limit`/`backup` (bird -p: "unexpected LIMIT") — bentuk benar:
                        # log "<file>" <size> "<backup>" { ... }; (size+backup sepasang).
                        _out="$_out $_lim \"$_bak\""
                        ;;
                    esac
                    case "$_r" in
                        all) _out="$_out all" ;;
                        classes\ *) _out="$_out { $(printf '%s' "${_r#classes }" | sed 's/,/, /g') }" ;;
                        '') ;;
                    esac
                    echo "$_out;"
                    _log_done=1
                    ;;
                syslog)
                    _out="log syslog"
                    case "$_rest" in name\ *)
                        _nm=${_rest#name }; _nm=${_nm%% *}; _r=${_rest#* }
                        _out="$_out name $_nm"
                        case "$_r" in *\ *\ *) _r=${_r#* * } ;; *) _r="" ;; esac
                        ;;
                        *) _r="$_rest" ;;
                    esac
                    case "$_r" in
                        all) _out="$_out all" ;;
                        classes\ *) _out="$_out { $(printf '%s' "${_r#classes }" | sed 's/,/, /g') }" ;;
                        '') ;;
                    esac
                    echo "$_out;"
                    _log_done=1
                    ;;
                stderr)
                    _out="log stderr"
                    case "$_rest" in
                        all) _out="$_out all" ;;
                        classes\ *) _out="$_out { $(printf '%s' "${_rest#classes }" | sed 's/,/, /g') }" ;;
                        '') ;;
                    esac
                    echo "$_out;"
                    _log_done=1
                    ;;
                udp)
                    _a=${_rest%% *}; _r=${_rest#* }
                    [ "$_a" = "$_rest" ] && _r=""
                    _out="log udp $_a"
                    case "$_r" in port\ *)
                        _pn=${_r#port }; _pn=${_pn%% *}
                        _out="$_out port $_pn"
                        case "$_r" in *\ *\ *) _r=${_r#* * } ;; *) _r="" ;; esac
                        ;;
                    esac
                    case "$_r" in
                        all) _out="$_out all" ;;
                        classes\ *) _out="$_out { $(printf '%s' "${_r#classes }" | sed 's/,/, /g') }" ;;
                        '') ;;
                    esac
                    echo "$_out;"
                    _log_done=1
                    ;;
            esac
        done <<EOF
$(grep '^log ' "$CONF" 2>/dev/null)
EOF
        [ "$_log_done" = "1" ] && echo ""
        # --- debug ---
        _dbg=$(grep '^debug ' "$CONF" 2>/dev/null)
        if [ -n "$_dbg" ]; then
            printf '%s\n' "$_dbg" | while read -r _ _kind _spec; do
                case "$_kind" in
                    protocols|channels|tables) echo "debug $_kind $(debug_spec_to_bird "$_spec");" ;;
                    commands) echo "debug commands $_spec;" ;;
                    latency)
                        case "$_spec" in
                            limit) _lv=$(grep '^debug latency limit ' "$CONF" | head -1 | awk '{print $4}'); echo "debug latency limit $(bird_time "$_lv");" ;;
                            *) echo "debug latency $_spec;" ;;
                        esac
                        ;;
                esac
            done
            echo ""
        fi
        # --- watchdog ---
        # TIME bertipe satuan (lihat bird_time di atas): intent polos -> <n>s.
        _wd=$(grep '^watchdog ' "$CONF" 2>/dev/null)
        if [ -n "$_wd" ]; then
            printf '%s\n' "$_wd" | while read -r _ _kind _val; do
                echo "watchdog $_kind $(bird_time "$_val");"
            done
            echo ""
        fi
        # --- mrtdump ---
        _mrt=$(grep '^mrtdump ' "$CONF" 2>/dev/null)
        if [ -n "$_mrt" ]; then
            printf '%s\n' "$_mrt" | while read -r _ _kind _spec; do
                case "$_kind" in
                    file) echo "mrtdump \"$_spec\";" ;;
                    protocols) echo "mrtdump protocols $(debug_spec_to_bird "$_spec");" ;;
                esac
            done
            echo ""
        fi
        # --- hostname ---
        _hn=$(grep '^hostname ' "$CONF" 2>/dev/null | head -1 | awk '{print $2}')
        [ -n "$_hn" ] && { echo "hostname \"$_hn\";"; echo ""; }
        # --- graceful restart wait ---
        _grw=$(grep '^graceful-restart wait ' "$CONF" 2>/dev/null | head -1 | awk '{print $3}')
        [ -n "$_grw" ] && { echo "graceful restart wait $_grw;"; echo ""; }
        # --- timeformat ---
        _tf=$(grep '^timeformat ' "$CONF" 2>/dev/null)
        if [ -n "$_tf" ]; then
            printf '%s\n' "$_tf" | while read -r _ _kind _rest; do
                case "$_rest" in *' limit '*)
                    _fmt=${_rest%%' limit '*}; _lr=${_rest#*' limit '}
                    _lim=${_lr%% *}; _fmt2=${_lr#* }
                    # BIRD 2.20: timeformat limit positional, TANPA kata kunci `limit`
                    # (bird -p: "unexpected LIMIT") — bentuk benar:
                    # timeformat <kind> "<fmt>" <detik> "<fmt2>";
                    echo "timeformat $_kind \"$_fmt\" $_lim \"$_fmt2\";"
                    ;;
                    *) echo "timeformat $_kind \"$_rest\";" ;;
                esac
            done
            echo ""
        fi
        # --- router id from ---
        _rif=$(grep '^router-id-from ' "$CONF" 2>/dev/null | head -1 | sed 's/^router-id-from //')
        if [ -n "$_rif" ]; then
            _out="router id from"
            for _tok in $_rif; do
                case "$_tok" in
                    -) _out="$_out -" ;;
                    -*) _t=${_tok#-}; _t=$(printf '%s' "$_t" | tr -d '"')
                        case "$_t" in */*) _out="$_out - $_t" ;; *) _out="$_out - \"$_t\"" ;; esac ;;
                    *) _t=$(printf '%s' "$_tok" | tr -d '"')
                        case "$_t" in */*) _out="$_out $_t" ;; *) _out="$_out \"$_t\"" ;; esac ;;
                esac
            done
            echo "$_out;"
            echo ""
        fi
        # --- define ---
        _def=$(grep '^define ' "$CONF" 2>/dev/null | sed 's/^define \([A-Za-z0-9_]*\) \(.*\)/define \1 = \2;/')
        [ -n "$_def" ] && { printf '%s\n' "$_def"; echo ""; }
        # --- attribute ---
        _at=$(grep '^attribute ' "$CONF" 2>/dev/null | sed 's/^attribute \([A-Za-z0-9_]*\) \([A-Za-z0-9_]*\)/attribute \1 \2;/')
        [ -n "$_at" ] && { printf '%s\n' "$_at"; echo ""; }
        # --- table ---
        for _tn in $(grep '^table ' "$CONF" 2>/dev/null | awk '{print $3}' | sort -u); do
            _nt=$(table_nettype "$_tn")
            _opts=$(grep "^table-opt $_tn " "$CONF" 2>/dev/null)
            if [ -z "$_opts" ]; then
                echo "$(nettype_to_bird "$_nt") table $(bird_ident "$_tn");"
            else
                echo "$(nettype_to_bird "$_nt") table $(bird_ident "$_tn") {"
                printf '%s\n' "$_opts" | while read -r _ _ _f _v; do
                    case "$_f" in
                        sorted|trie) echo "    $_f $_v;" ;;
                        debug) echo "    debug $(debug_spec_to_bird "$_v");" ;;
                        min-settle-time) echo "    min settle time $_v;" ;;
                        max-settle-time) echo "    max settle time $_v;" ;;
                        gc-threshold) echo "    gc threshold $_v;" ;;
                        gc-period) echo "    gc period $_v;" ;;
                    esac
                done
                echo "};"
            fi
        done
        grep -q '^table ' "$CONF" 2>/dev/null && echo ""
        # --- mpls domain (EKSPERIMENTAL) ---
        for _dm in $(grep '^mpls domain ' "$CONF" 2>/dev/null | awk '{print $3}' | sort -u); do
            _lrs=$(grep "^mpls label-range $_dm " "$CONF" 2>/dev/null)
            if [ -z "$_lrs" ]; then
                echo "mpls domain $(bird_ident "$_dm");"
            else
                echo "mpls domain $(bird_ident "$_dm") {"
                printf '%s\n' "$_lrs" | while read -r _ _ _ _rng _st _ln; do
                    echo "    label range $(bird_ident "$_rng") {"
                    echo "        start $_st;"
                    echo "        length $_ln;"
                    echo "    };"
                done
                echo "};"
            fi
        done
        grep -q '^mpls domain ' "$CONF" 2>/dev/null && echo ""
        # --- template ---
        _tpl=$(grep '^template ' "$CONF" 2>/dev/null)
        if [ -n "$_tpl" ]; then
            printf '%s\n' "$_tpl" | while read -r _ _tp _tn _f _fp; do
                if [ "$_f" = "from" ]; then
                    echo "template $_tp $(bird_ident "$_tn") from $(bird_ident "$_fp") {"
                else
                    echo "template $_tp $(bird_ident "$_tn") {"
                fi
                echo "};"
            done
        fi
    } > "$_tmp" || die "cannot write $_tmp"
    mv "$_tmp" "$SECTION" || die "cannot write $SECTION"
    chmod 644 "$SECTION" 2>/dev/null || true
    echo "global section written: $SECTION"
    _birdsh="$(dirname "$0")/titian-bird.sh"
    if [ -x "$_birdsh" ]; then
        "$_birdsh" generate global || exit 33
    else
        echo "Warning: $_birdsh not found; section only written, not yet applied" >&2
    fi
}

case "$1" in
    touch) touch_conf; echo "bird-global" ;;
    include-add) shift; cmd_include_add "$@" ;;
    include-del) shift; cmd_include_del "$@" ;;
    cli-add) shift; cmd_cli_add "$@" ;;
    cli-del) shift; cmd_cli_del "$@" ;;
    log-add) shift; cmd_log_add "$@" ;;
    log-del) shift; cmd_log_del "$@" ;;
    debug-set) shift; cmd_debug_set "$@" ;;
    debug-del) shift; cmd_debug_del "$@" ;;
    debug-commands-set) shift; cmd_debug_commands_set "$@" ;;
    debug-commands-del) cmd_debug_commands_del ;;
    debug-latency-set) shift; cmd_debug_latency_set "$@" ;;
    debug-latency-del) cmd_debug_latency_del ;;
    debug-latency-limit-set) shift; cmd_debug_latency_limit_set "$@" ;;
    debug-latency-limit-del) cmd_debug_latency_limit_del ;;
    watchdog-warning-set) shift; cmd_watchdog_warning_set "$@" ;;
    watchdog-warning-del) cmd_watchdog_warning_del ;;
    watchdog-timeout-set) shift; cmd_watchdog_timeout_set "$@" ;;
    watchdog-timeout-del) cmd_watchdog_timeout_del ;;
    mrtdump-file-set) shift; cmd_mrtdump_file_set "$@" ;;
    mrtdump-file-del) cmd_mrtdump_file_del ;;
    mrtdump-protocols-set) shift; cmd_mrtdump_protocols_set "$@" ;;
    mrtdump-protocols-del) cmd_mrtdump_protocols_del ;;
    hostname-set) shift; cmd_hostname_set "$@" ;;
    hostname-del) cmd_hostname_del ;;
    graceful-restart-wait-set) shift; cmd_gr_wait_set "$@" ;;
    graceful-restart-wait-del) cmd_gr_wait_del ;;
    graceful-restart-recovery-set) shift; cmd_gr_recovery_set "$@" ;;
    graceful-restart-recovery-del) cmd_gr_recovery_del ;;
    timeformat-set) shift; cmd_timeformat_set "$@" ;;
    timeformat-del) shift; cmd_timeformat_del "$@" ;;
    router-id-from-set) shift; cmd_router_id_from_set "$@" ;;
    router-id-from-del) cmd_router_id_from_del ;;
    define-add) shift; cmd_define_add "$@" ;;
    define-del) shift; cmd_define_del "$@" ;;
    attribute-add) shift; cmd_attribute_add "$@" ;;
    attribute-del) shift; cmd_attribute_del "$@" ;;
    table-add) shift; cmd_table_add "$@" ;;
    table-del) shift; cmd_table_del "$@" ;;
    table-set) shift; cmd_table_set "$@" ;;
    table-unset) shift; cmd_table_unset "$@" ;;
    show-tables) cmd_show_tables ;;
    template-add) shift; cmd_template_add "$@" ;;
    template-del) shift; cmd_template_del "$@" ;;
    mpls-domain-add) shift; cmd_mpls_domain_add "$@" ;;
    mpls-domain-del) shift; cmd_mpls_domain_del "$@" ;;
    mpls-label-range-add) shift; cmd_mpls_label_range_add "$@" ;;
    mpls-label-range-del) shift; cmd_mpls_label_range_del "$@" ;;
    generate) cmd_generate ;;
    show|status) cmd_show ;;
    *) echo "Usage: $0 {touch|include-add FILE|include-del FILE|cli-add PATH [restrict]|cli-del PATH|log-add DEST...|log-del DEST...|debug-set KIND SPEC|debug-del KIND|debug-commands-set N|debug-commands-del|debug-latency-set on|off|debug-latency-del|debug-latency-limit-set TIME|debug-latency-limit-del|watchdog-warning-set TIME|watchdog-warning-del|watchdog-timeout-set TIME|watchdog-timeout-del|mrtdump-file-set PATH|mrtdump-file-del|mrtdump-protocols-set SPEC|mrtdump-protocols-del|hostname-set NAME|hostname-del|graceful-restart-wait-set N|graceful-restart-wait-del|graceful-restart-recovery-set on|off|graceful-restart-recovery-del|timeformat-set KIND FORMAT [limit N FORMAT2]|timeformat-del KIND|router-id-from-set PATTERN...|router-id-from-del|define-add NAME EXPR|define-del NAME|attribute-add TYPE NAME|attribute-del NAME|table-add NETTYPE NAME|table-del NAME|table-set NAME FIELD VALUE|table-unset NAME FIELD|show-tables|template-add PROTO NAME [from PARENT]|template-del PROTO NAME|mpls-domain-add NAME|mpls-domain-del NAME|mpls-label-range-add DOMAIN RANGE START LENGTH|mpls-label-range-del DOMAIN RANGE|generate|show}" >&2; exit 2 ;;
esac
