#!/bin/sh
# TITIAN Fase 1 — installer tree + service di VM lab (Debian/FreeBSD).
# Dijalankan sebagai root dari direktori sumber titian-cli/ yang sudah
# disalin ke VM (mis. /tmp/titian-cli). TIDAK menginstal klish/BIRD
# (itu langkah terpisah); skrip ini merakit tree, helper, wrapper,
# seed bird.conf, dan service boot.
# Penggunaan: ./titian-install.sh [--bindir /opt/titian/bin] [--asn <N>]
# POSIX sh.
set -u
SRC=$(cd "$(dirname "$0")/.." && pwd)
OS=$(uname -s)
ROOT=/opt/titian
BIN=$ROOT/bin
ASN=64512
while [ $# -gt 0 ]; do
    case "$1" in
        --bindir) BIN=$2; shift 2 ;;
        --asn) ASN=$2; shift 2 ;;
        *) echo "Usage: $0 [--bindir DIR] [--asn N]" >&2; exit 2 ;;
    esac
done
case "$ASN" in ''|*[!0-9]*) echo "Error: --asn must be a number" >&2; exit 2 ;; esac
if [ ! -x "$BIN/clish" ]; then
    echo "Error: clish not found in $BIN (build/install klish first)" >&2
    exit 33
fi
echo "== TITIAN install: OS=$OS SRC=$SRC BIN=$BIN =="
if [ "$OS" = "FreeBSD" ]; then
    TREE_OS="freebsd"
else
    TREE_OS="linux"
fi

# --- backup instalasi lama (bila ada) ---
# HANYA etc/ + sbin/ milik titian yang dipindah; bin/ lib/ include/
# (hasil make install klish) TIDAK BOLEH ikut pindah, kalau tidak
# clish/konfd hilang dan service gagal start (bug 28 Okt 2026).
if [ -d "$ROOT/etc" ] || [ -d "$ROOT/sbin" ]; then
    ts=$(date +%Y%m%d-%H%M%S)
    echo "-- backing up old etc/sbin -> ${ROOT}.bak-$ts"
    mkdir -p "${ROOT}.bak-$ts" || exit 33
    [ -d "$ROOT/etc" ] && mv "$ROOT/etc" "${ROOT}.bak-$ts/etc"
    [ -d "$ROOT/sbin" ] && mv "$ROOT/sbin" "${ROOT}.bak-$ts/sbin"
fi
mkdir -p "$ROOT/etc/clish-en" "$ROOT/etc/clish" "$ROOT/sbin" \
         "$ROOT/etc/db" "$ROOT/etc/bird.d" "$ROOT/etc/bird-backup" \
         "$ROOT/etc/netstate" "$ROOT/etc/checkpoints" || exit 33

# --- rakit tree root (common + per-OS; file per-OS menimpa nama sama) ---
COMMON="bird.xml common.xml conf-fw.xml conf-layer2.xml conf-services.xml conf-route6.xml conf-serv-ssh.xml conf-sys-dns.xml \
conf-sys.xml configure-mode.xml en-checkpoint.xml en-rename.xml en-show.xml en-show-hw.xml enable-mode.xml \
ping.xml startup.xml types.xml types-dev.xml types-ip6.xml"
LINUX_ONLY="conf-if-bond.xml conf-if-eth.xml conf-if-eth-opt.xml conf-if-lo.xml \
conf-if-vlan.xml conf-if-vxlan.xml conf-route.xml conf-bras.xml en-show-if-vlan.xml en-show-if-bond.xml en-show-if-vxlan.xml"
FBSD_ONLY="conf-if-eth-fbsd.xml conf-if-vlan-fbsd.xml conf-if-lagg-fbsd.xml conf-if-vxlan-fbsd.xml \
conf-if-lo-fbsd.xml conf-if-opt-fbsd.xml conf-route-fbsd.xml en-show-if-vlan-fbsd.xml en-show-if-lagg.xml en-show-if-vxlan-fbsd.xml"
for f in $COMMON; do
    cp "$SRC/tree/$f" "$ROOT/etc/clish-en/$f" || { echo "Error: copy $f" >&2; exit 33; }
done
if [ "$TREE_OS" = "freebsd" ]; then
    for f in $FBSD_ONLY; do
        cp "$SRC/tree/$f" "$ROOT/etc/clish-en/$f" || { echo "Error: copy $f" >&2; exit 33; }
    done
else
    for f in $LINUX_ONLY; do
        cp "$SRC/tree/$f" "$ROOT/etc/clish-en/$f" || { echo "Error: copy $f" >&2; exit 33; }
    done
fi
# tree non-root (subset rtcli, path sudah disesuaikan)
for f in "$SRC"/tree-nonroot/*.xml; do
    cp "$f" "$ROOT/etc/clish/" || { echo "Error: copy $f" >&2; exit 33; }
done
# sesuaikan RT_BIN literal di installed startup.xml/info-mode bila klish dari port
if [ "$BIN" != "$ROOT/bin" ]; then
    sed -i '' "s#$ROOT/bin#$BIN#g" "$ROOT/etc/clish-en/startup.xml" 2>/dev/null || \
        sed -i "s#$ROOT/bin#$BIN#g" "$ROOT/etc/clish-en/startup.xml"
    sed -i '' "s#$ROOT/bin#$BIN#g" "$ROOT/etc/clish/info-mode.xml" 2>/dev/null || \
        sed -i "s#$ROOT/bin#$BIN#g" "$ROOT/etc/clish/info-mode.xml"
fi

# --- helper sbin ---
for f in "$SRC"/sbin/titian-*.sh; do
    cp "$f" "$ROOT/sbin/" || { echo "Error: copy $f" >&2; exit 33; }
done
chmod +x "$ROOT"/sbin/*.sh
# --- titian-api (daemon Python, main; Linux + FreeBSD) ---
# Daemon .py tidak ikut glob titian-*.sh di atas — copy eksplisit.
if [ -f "$SRC/sbin/titian-api.py" ]; then
    cp "$SRC/sbin/titian-api.py" "$ROOT/sbin/" || { echo "Error: copy titian-api.py" >&2; exit 33; }
    chmod +x "$ROOT/sbin/titian-api.py"
    # Contoh config (template saja — JANGAN menimpa config berisi token).
    mkdir -p /usr/local/etc
    if [ -f "$SRC/doc/titian-api.conf.example" ]; then
        cp "$SRC/doc/titian-api.conf.example" /usr/local/etc/titian-api.conf.example \
            || echo "-- WARNING: failed to install titian-api.conf.example" >&2
    fi
fi
# --- isolir web (halaman untuk klien terisolir; BRAS T6) ---
# Daemon .py tidak ikut glob titian-*.sh di atas — copy eksplisit.
# Layer 2 helper (CGNAT/SNMP/hotspot) — .py, copy eksplisit.
for f in titian-services.py titian-dhcprelay.py titian-dhcpv6.py titian-flowd.py; do
    if [ -f "$SRC/sbin/$f" ]; then
        cp "$SRC/sbin/$f" "$ROOT/sbin/" || { echo "Error: copy $f" >&2; exit 33; }
        chmod +x "$ROOT/sbin/$f"
    fi
done
if [ -f "$SRC/sbin/titian-layer2.py" ]; then
    cp "$SRC/sbin/titian-layer2.py" "$ROOT/sbin/" || { echo "Error: copy titian-layer2.py" >&2; exit 33; }
    chmod +x "$ROOT/sbin/titian-layer2.py"
    cp "$SRC/sbin/titian-hotspot-portal.py" "$ROOT/sbin/" || { echo "Error: copy titian-hotspot-portal.py" >&2; exit 33; }
    chmod +x "$ROOT/sbin/titian-hotspot-portal.py"
fi
if [ -f "$SRC/sbin/isolir-web.py" ]; then
    cp "$SRC/sbin/isolir-web.py" "$ROOT/sbin/" || { echo "Error: copy isolir-web.py" >&2; exit 33; }
    chmod +x "$ROOT/sbin/isolir-web.py"
    # Direktori konten + halaman default (hanya bila belum ada —
    # JANGAN menimpa halaman yang sudah dikustom operator).
    mkdir -p "$ROOT/isolir" || { echo "Error: mkdir $ROOT/isolir" >&2; exit 33; }
    if [ ! -f "$ROOT/isolir/index.html" ] && [ -f "$SRC/install/isolir/index.html" ]; then
        cp "$SRC/install/isolir/index.html" "$ROOT/isolir/index.html" \
            || echo "-- WARNING: failed to install isolir index.html" >&2
    fi
fi
if [ "$TREE_OS" = "linux" ]; then
    for f in ether_tools.sh drivers.sh set_irq_affinity.sh udev_generator.sh; do
        [ -f "$SRC/sbin/$f" ] && cp "$SRC/sbin/$f" "$ROOT/sbin/" && chmod +x "$ROOT/sbin/$f"
    done
fi

# --- wrapper ---
cat > /usr/local/bin/titian <<EOF
#!/bin/sh
# TITIAN CLI wrapper (root -> tree clish-en, non-root -> tree clish).
ROOT=$ROOT
BIN=$BIN
if [ ! -x "\$BIN/clish" ]; then BIN=/usr/local/bin; fi
export LD_LIBRARY_PATH=\$ROOT/lib\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}
export PATH=/sbin:/usr/sbin:/bin:/usr/bin:/usr/local/sbin:/usr/local/bin:\$BIN
if [ "\$(id -u)" = "0" ]; then
    exec "\$BIN/clish" -l -x "\$ROOT/etc/clish-en" "\$@"
else
    cd /tmp 2>/dev/null || true
    exec "\$BIN/clish" -l -x "\$ROOT/etc/clish" "\$@"
fi
EOF
chmod +x /usr/local/bin/titian
ln -sf /usr/local/bin/titian /usr/local/bin/cli
# wrapper tool rekomendasi tuning (read-only; skrip di sbin)
cat > /usr/local/bin/titian-tune-recommend <<EOF
#!/bin/sh
# TITIAN tuning recommendations (read-only) — wrapper gaya titian.
exec $ROOT/sbin/titian-tune-recommend.sh "\$@"
EOF
chmod +x /usr/local/bin/titian-tune-recommend

# --- bird.d templates ---
for f in "$SRC"/bird.d/*.conf; do
    cp "$f" "$ROOT/etc/bird.d/" || { echo "Error: copy $f" >&2; exit 33; }
done

# --- seed bird.conf (backup dulu bila ada tanpa marker titian) ---
if [ "$OS" = "FreeBSD" ]; then
    BIRDCONF=/usr/local/etc/bird.conf
else
    BIRDCONF=/etc/bird/bird.conf
fi
mkdir -p "$(dirname "$BIRDCONF")"
PRIMARY=""
if [ "$OS" = "FreeBSD" ]; then
    PRIMARY=$(ifconfig 2>/dev/null | awk '/^[[:space:]]*inet / && $2 != "127.0.0.1" {print $2; exit}')
else
    PRIMARY=$(hostname -I 2>/dev/null | awk '{print $1}')
fi
[ -n "$PRIMARY" ] || PRIMARY="192.0.2.1"
if [ -f "$BIRDCONF" ] && grep -q '#-BGP-#' "$BIRDCONF" 2>/dev/null; then
    echo "-- bird.conf already has titian marker, kept as-is: $BIRDCONF"
else
    if [ -f "$BIRDCONF" ]; then
        cp -f "$BIRDCONF" "$ROOT/etc/bird-backup/bird.conf.pre-titian"
        echo "-- backing up old bird.conf -> $ROOT/etc/bird-backup/bird.conf.pre-titian"
    fi
    cat > "$BIRDCONF" <<EOF
# TITIAN seed bird.conf — section antar marker dikelola generator
# (bird view: generate <section>); jangan edit manual antar marker.
# ASN global router ini: protocol bgp memakai "local as TITIAN_ASN;"
# (ubah angka di sini, atau install ulang dengan --asn <N>).
# Log BIRD: /var/log/bird/bird.log (rotasi: logrotate/newsyslog, simpan 3).
router id $PRIMARY;
define TITIAN_ASN = $ASN;
log "/var/log/bird/bird.log" all;
#-FUNCTION-#
#-ENDFUNCTION-#
#-FILTER-#
#-ENDFILTER-#
#-PROTOCOL-#
protocol device {
    scan time 10;
}
protocol kernel {
    ipv4 { import none; export none; };
}
protocol kernel {
    ipv6 { import none; export none; };
}
#-ENDPROTOCOL-#
#-PROTOCOL-STATIC-#
#-ENDPROTOCOL-STATIC-#
#-BGP-#
#-ENDBGP-#
#-OSPF-#
#-ENDOSPF-#
#-DIRECT-#
#-ENDDIRECT-#
#-BFD-#
#-ENDBFD-#
#-PIPE-#
#-ENDPIPE-#
EOF
    echo "-- seed bird.conf ditulis (router id $PRIMARY)"
fi

# --- upgrade header lama: tambah define TITIAN_ASN + log bila belum ada ---
# (instalasi lama sudah bermarker sehingga seed di atas dilewati.)
if ! grep -q '^define TITIAN_ASN' "$BIRDCONF" 2>/dev/null; then
    cp -f "$BIRDCONF" "$ROOT/etc/bird-backup/bird.conf.pre-asn-log" || exit 33
    awk -v asn="$ASN" '/^router id / { print; print "define TITIAN_ASN = " asn ";"; print "log \"/var/log/bird/bird.log\" all;"; next } { print }' \
        "$BIRDCONF" > "$BIRDCONF.tmp" || exit 33
    mv "$BIRDCONF.tmp" "$BIRDCONF" || exit 33
    echo "-- bird.conf header: added TITIAN_ASN define + logging (backup: bird.conf.pre-asn-log)"
elif ! grep -q '^log "/var/log/bird/bird.log"' "$BIRDCONF" 2>/dev/null; then
    cp -f "$BIRDCONF" "$ROOT/etc/bird-backup/bird.conf.pre-asn-log" || exit 33
    awk '/^define TITIAN_ASN/ { print; print "log \"/var/log/bird/bird.log\" all;"; next } { print }' \
        "$BIRDCONF" > "$BIRDCONF.tmp" || exit 33
    mv "$BIRDCONF.tmp" "$BIRDCONF" || exit 33
    echo "-- bird.conf header: added logging (backup: bird.conf.pre-asn-log)"
fi

# --- direktori log + rotasi (default: harian, simpan 3 arsip gzip) ---
mkdir -p /var/log/bird || exit 33
if [ "$TREE_OS" = "freebsd" ]; then
    chown root:wheel /var/log/bird 2>/dev/null || true
    chmod 0755 /var/log/bird
    mkdir -p /usr/local/etc/newsyslog.conf.d
    cp "$SRC/install/newsyslog/titian-bird.conf" /usr/local/etc/newsyslog.conf.d/titian-bird.conf \
        || echo "-- WARNING: failed to install newsyslog titian-bird" >&2
    cp "$SRC/install/newsyslog/titian-bird-reopen" /usr/local/sbin/titian-bird-reopen \
        || echo "-- WARNING: failed to install titian-bird-reopen" >&2
    chmod +x /usr/local/sbin/titian-bird-reopen 2>/dev/null || true
else
    if id bird >/dev/null 2>&1; then chown bird:bird /var/log/bird; fi
    chmod 0755 /var/log/bird
    if command -v logrotate >/dev/null 2>&1; then
        cp "$SRC/install/logrotate/titian-bird" /etc/logrotate.d/titian-bird \
            || echo "-- WARNING: failed to install logrotate titian-bird" >&2
    else
        echo "-- WARNING: logrotate not installed; install it first (apt-get install logrotate) then copy install/logrotate/titian-bird to /etc/logrotate.d/" >&2
    fi
fi

# --- parse-check seed ---
BIRDBIN=$(command -v bird || echo "")
[ -n "$BIRDBIN" ] || { [ -x /usr/sbin/bird ] && BIRDBIN=/usr/sbin/bird; } || \
    { [ -x /usr/local/sbin/bird ] && BIRDBIN=/usr/local/sbin/bird; }
if [ -n "$BIRDBIN" ] && [ -x "$BIRDBIN" ]; then
    "$BIRDBIN" -p -c "$BIRDCONF" || { echo "Error: seed bird.conf failed to parse" >&2; exit 33; }
    echo "-- seed bird.conf parse passed"
else
    echo "-- WARNING: bird binary not found, parse check skipped"
fi

# --- service boot ---
if [ "$TREE_OS" = "freebsd" ]; then
    cat > /usr/local/etc/rc.d/titian <<'EOS'
#!/bin/sh
# PROVIDE: titian
# REQUIRE: DAEMON
# KEYWORD: shutdown
. /etc/rc.subr
name="titian"
rcvar="titian_enable"
pidfile="/var/run/titian-konfd.pid"
procname="/opt/titian/bin/konfd"
command="/opt/titian/sbin/titian-boot.sh"
start_cmd="titian_start"
stop_cmd="titian_stop"
titian_start() {
    /opt/titian/sbin/titian-boot.sh
}
titian_stop() {
    if [ -f /var/run/titian-konfd.pid ]; then
        kill "$(cat /var/run/titian-konfd.pid)" 2>/dev/null || true
        rm -f /var/run/titian-konfd.pid /tmp/konfd.socket
    else
        pkill -f '/opt/titian/bin/konfd|/usr/local/bin/konfd' 2>/dev/null || true
        rm -f /tmp/konfd.socket
    fi
}
load_rc_config $name
run_rc_command "$1"
EOS
    chmod +x /usr/local/etc/rc.d/titian
    # --- titian-api rc.d (FreeBSD) ---
    # daemon(8) -P writes the SUPERVISOR pid; -p writes the child
    # python pid, which rc.subr then rejects ("not running") because
    # it compares the pidfile process against procname=daemon.
    # procname is pinned for the same reason. Restart then stops the
    # supervisor, which terminates the child - one instance only.
    PYBIN=$(command -v python3.12 || command -v python3 || echo /usr/local/bin/python3.12)
    cat > /usr/local/etc/rc.d/titian-api <<'EOS'
#!/bin/sh
# PROVIDE: titian_api
# REQUIRE: NETWORKING
# KEYWORD: shutdown
. /etc/rc.subr
name="titian_api"
rcvar="titian_api_enable"
command="/usr/sbin/daemon"
command_args="-f -P /var/run/titian-api.pid -o /var/log/titian-api.log __PYBIN__ /opt/titian/sbin/titian-api.py serve --config /usr/local/etc/titian-api.conf"
pidfile="/var/run/titian-api.pid"
procname="/usr/sbin/daemon"
load_rc_config $name
run_rc_command "$1"
EOS
    sed -i '' "s|__PYBIN__|$PYBIN|" /usr/local/etc/rc.d/titian-api 2>/dev/null || sed -i "s|__PYBIN__|$PYBIN|" /usr/local/etc/rc.d/titian-api
    chmod +x /usr/local/etc/rc.d/titian-api
    if command -v sysrc >/dev/null 2>&1; then
        sysrc titian_enable=YES
        sysrc titian_api_enable=YES
    # BIRD daemon: titian bird-view butuh birdc configure -> daemon harus jalan
    grep -q '^bird_enable=' /etc/rc.conf 2>/dev/null || echo 'bird_enable="YES"' >> /etc/rc.conf >/dev/null
    else
        grep -q '^titian_enable=' /etc/rc.conf 2>/dev/null || echo 'titian_enable="YES"' >> /etc/rc.conf
        grep -q '^titian_api_enable=' /etc/rc.conf 2>/dev/null || echo 'titian_api_enable="YES"' >> /etc/rc.conf
    fi
    echo "-- titian rc script installed + enabled"
else
    cat > /etc/systemd/system/titian.service <<'EOS'
[Unit]
Description=Titian CLI (klish konfd + startup-config replay)
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/opt/titian/sbin/titian-boot.sh
ExecStop=/bin/sh -c 'if [ -f /var/run/titian-konfd.pid ]; then kill $(cat /var/run/titian-konfd.pid) 2>/dev/null || true; rm -f /var/run/titian-konfd.pid /tmp/konfd.socket; fi'
StandardOutput=journal

[Install]
WantedBy=multi-user.target
EOS
    if command -v systemctl >/dev/null 2>&1; then
        systemctl daemon-reload
        systemctl enable titian.service >/dev/null 2>&1 || true
        echo "-- titian systemd unit installed + enabled"
    fi
    # --- titian-api systemd unit (Linux) ---
    # enable SAJA (tidak auto-start): daemon butuh token dulu — operator
    # jalankan `titian-api.py gentoken --name <nama>` lalu
    # `systemctl start titian-api.service`.
    if [ -f "$SRC/install/systemd/titian-api.service" ]; then
        cp "$SRC/install/systemd/titian-api.service" /etc/systemd/system/titian-api.service \
            || echo "-- WARNING: failed to install titian-api.service" >&2
        if command -v systemctl >/dev/null 2>&1; then
            systemctl daemon-reload
            systemctl enable titian-api.service >/dev/null 2>&1 || true
            echo "-- titian-api systemd unit installed + enabled (belum start — buat token dulu)"
        fi
    fi
    # --- titian-isolir-web systemd unit (Linux) ---
    # enable SAJA (tidak auto-start saat install): daemon bind ke IP
    # gateway PPPoE 10.99.44.1 yang baru ada saat sesi PPPoE aktif —
    # unit retry sendiri (Restart=on-failure) sampai IP itu muncul,
    # dan jalan normal sesudah reboot. Operator bisa juga start manual:
    # `systemctl start titian-isolir-web.service`.
    if [ -f "$SRC/install/systemd/titian-isolir-web.service" ]; then
        cp "$SRC/install/systemd/titian-isolir-web.service" /etc/systemd/system/titian-isolir-web.service \
            || echo "-- WARNING: failed to install titian-isolir-web.service" >&2
        if command -v systemctl >/dev/null 2>&1; then
            systemctl daemon-reload
            systemctl enable titian-isolir-web.service >/dev/null 2>&1 || true
            echo "-- titian-isolir-web systemd unit installed + enabled (belum start — mulai sendiri sesudah boot / start manual)"
        fi
    fi
    # --- Layer 2 service units (Linux): enable saja; daemon jalan
    # saat service di-enable via CLI / boot safety net.
    for u in titian-hotspot titian-dhcprelay titian-dhcpv6 titian-dns-cache titian-flow; do
        if [ -f "$SRC/install/systemd/$u.service" ]; then
            cp "$SRC/install/systemd/$u.service" "/etc/systemd/system/$u.service" \
                || echo "-- WARNING: failed to install $u.service" >&2
        fi
    done
    if command -v systemctl >/dev/null 2>&1; then
        systemctl daemon-reload
        systemctl enable titian-hotspot titian-dhcprelay titian-dhcpv6 titian-dns-cache titian-flow >/dev/null 2>&1 || true
        echo "-- Layer 2 systemd units installed + enabled"
    fi
fi

# --- mulai service + verifikasi parse tree ---
if [ "$TREE_OS" = "freebsd" ]; then
    service titian start 2>&1 || /opt/titian/sbin/titian-boot.sh 2>&1
else
    if command -v systemctl >/dev/null 2>&1; then
        systemctl start titian.service 2>&1 || /opt/titian/sbin/titian-boot.sh 2>&1
    else
        /opt/titian/sbin/titian-boot.sh 2>&1
    fi
fi
sleep 1
if [ -S /tmp/konfd.socket ]; then
    echo "-- konfd socket OK: /tmp/konfd.socket"
else
    echo "-- WARNING: konfd socket not found (check /var/log/titian-konfd.log)"
fi
printf 'help\n' > /tmp/titian-parse-test.cmd
if "$BIN/clish" -x "$ROOT/etc/clish-en" -w enable-view /tmp/titian-parse-test.cmd 2>&1 | head -20; then
    echo "-- tree parse check done (see help output above)"
fi
echo "== TITIAN install selesai =="
if [ "$TREE_OS" = "linux" ] && [ -f /etc/systemd/system/titian-api.service ]; then
    echo "-- titian-api: unit terpasang (enable, belum start). Langkah lanjut:"
    echo "   1. cp /usr/local/etc/titian-api.conf.example /usr/local/etc/titian-api.conf"
    echo "      (ubah bind ke IP manajemen; JANGAN 0.0.0.0) lalu chmod 600"
    echo "   2. /opt/titian/sbin/titian-api.py gentoken --name <nama-nas>"
    echo "   3. systemctl start titian-api.service"
    echo "   4. curl -k https://<ip-mgmt>:8443/api/v1/health -H 'Authorization: Bearer <token>'"
fi
if [ "$TREE_OS" = "linux" ] && [ -f /etc/systemd/system/titian-isolir-web.service ]; then
    echo "-- titian-isolir-web: unit terpasang (enable, belum start)."
    echo "   Mulai manual: systemctl start titian-isolir-web.service"
    echo "   (atau reboot — unit retry sendiri sampai IP gateway PPPoE 10.99.44.1 ada)."
fi
