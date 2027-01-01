#!/bin/sh
# TITIAN — .deb build + packaging driver (run ON the Debian 13 guest, as root).
# Flow: build klish 2.2.5 (prefix /opt/titian) -> run the main installer
# (live upgrade; old etc/sbin are backed up to /opt/titian.bak-<ts>) ->
# restore runtime state (startup-config, checkpoints, netstate,
# bird-backup, sysctl) from .bak -> restart titian.service -> stage
# the .deb FROM SOURCE (not from live, so it stays clean of .bak files
# and runtime state) -> dpkg-deb -b.
# Usage (on the guest, from a repo checkout):
#   sudo debian/build.sh [--src DIR] [--klish-tar FILE] [--out FILE] [--asn N]
# Defaults: SRC=parent dir of debian/ ; KLISH_TARBALL=/tmp/titian-build/klish-2.2.5.tar.xz
#           OUT=/tmp/titian_<version>_amd64.deb (version read from debian/changelog) ; ASN=64512
# Per-step logs in /tmp/titian-build-020/*.log
set -eu

SRC=""
KLISH_TARBALL="/tmp/titian-build/klish-2.2.5.tar.xz"
OUT=""
ASN="64512"
while [ $# -gt 0 ]; do
    case "$1" in
        --src) SRC="$2"; shift 2 ;;
        --klish-tar) KLISH_TARBALL="$2"; shift 2 ;;
        --out) OUT="$2"; shift 2 ;;
        --asn) ASN="$2"; shift 2 ;;
        *) echo "Usage: $0 [--src DIR] [--klish-tar FILE] [--out FILE] [--asn N]" >&2; exit 2 ;;
    esac
done
[ -n "$SRC" ] || SRC=$(cd "$(dirname "$0")/.." && pwd)
[ "$(id -u)" = "0" ] || { echo "Error: run as root (sudo)" >&2; exit 2; }
[ -x "$SRC/install/titian-install.sh" ] || { echo "Error: installer not found in $SRC/install/" >&2; exit 2; }
[ -f "$SRC/debian/control" ] || { echo "Error: debian/control not found in $SRC/debian/" >&2; exit 2; }
[ -f "$SRC/debian/changelog" ] || { echo "Error: debian/changelog not found in $SRC/debian/" >&2; exit 2; }
# Version is the single source of truth in debian/changelog (first stanza).
VERSION=$(sed -n '1s/^titian (\(.*\)) .*/\1/p' "$SRC/debian/changelog")
[ -n "$VERSION" ] || { echo "Error: cannot parse version from $SRC/debian/changelog" >&2; exit 2; }
[ -n "$OUT" ] || OUT="/tmp/titian_${VERSION}_amd64.deb"
[ -f "$KLISH_TARBALL" ] || { echo "Error: klish tarball not found: $KLISH_TARBALL" >&2; exit 2; }
for t in gcc make tar xz dpkg-deb nproc; do
    command -v "$t" >/dev/null 2>&1 || { echo "Error: tool not found: $t" >&2; exit 2; }
done

BUILD=/tmp/titian-build-020
rm -rf "$BUILD"
mkdir -p "$BUILD"
echo "== TITIAN $VERSION build: SRC=$SRC KLISH=$KLISH_TARBALL OUT=$OUT ASN=$ASN =="

# --- 1. klish 2.2.5 ---
echo "-- [1/5] building klish 2.2.5 (prefix /opt/titian) --"
mkdir -p "$BUILD/klish-src"
tar -xJf "$KLISH_TARBALL" -C "$BUILD/klish-src"
KDIR="$BUILD/klish-src/klish-2.2.5"
[ -d "$KDIR" ] || { echo "Error: klish directory not found after extract" >&2; ls "$BUILD/klish-src" >&2; exit 2; }
cd "$KDIR"
./configure --prefix=/opt/titian > "$BUILD/klish-configure.log" 2>&1 || { echo "Error: klish configure failed (see $BUILD/klish-configure.log)" >&2; tail -20 "$BUILD/klish-configure.log" >&2; exit 2; }
grep -E "expat|readline" "$BUILD/klish-configure.log" | tail -5 || true
make -j"$(nproc)" > "$BUILD/klish-make.log" 2>&1 || { echo "Error: klish make failed (see $BUILD/klish-make.log)" >&2; tail -20 "$BUILD/klish-make.log" >&2; exit 2; }
make install > "$BUILD/klish-install.log" 2>&1 || { echo "Error: klish make install failed (see $BUILD/klish-install.log)" >&2; tail -20 "$BUILD/klish-install.log" >&2; exit 2; }
[ -x /opt/titian/bin/clish ] && [ -x /opt/titian/bin/konfd ] || { echo "Error: klish not installed in /opt/titian/bin" >&2; exit 2; }
echo "-- klish installed:"; ls -la /opt/titian/bin/; ldd /opt/titian/bin/clish | grep -E "expat|readline" || echo "(ldd: libexpat/readline not shown — check manually)"

# --- 2. main installer (live upgrade) ---
echo "-- [2/5] main installer (live) --"
cd "$SRC"
./install/titian-install.sh --asn "$ASN" > "$BUILD/install.log" 2>&1 || { echo "Error: installer failed (see $BUILD/install.log)" >&2; tail -30 "$BUILD/install.log" >&2; exit 2; }
tail -5 "$BUILD/install.log"

# --- 3. restore runtime state from the installer's .bak ---
echo "-- [3/5] restoring runtime state (startup-config etc.) --"
BAK=$(ls -dt /opt/titian.bak-* 2>/dev/null | head -1 || true)
if [ -n "$BAK" ] && [ -d "$BAK/etc" ]; then
    # bras.conf + isolated.conf: TIDAK ada di startup-config (password
    # user + baris IPoE by design tidak tersimpan di sana) — tanpa
    # restore ini build menghilangkan konfigurasi BRAS (insiden 0.3.0,
    # 10 Des 2026: password PPPoE + ipoe-enable/ipoe-pool hilang,
    # chap-secrets 0 byte, auth gagal sampai bras.conf dipulihkan
    # manual dari .bak + apply-all).
    for f in startup-config sysctl.titian sysctl.titian.prev bras.conf isolated.conf; do
        [ -f "$BAK/etc/$f" ] && cp -a "$BAK/etc/$f" /opt/titian/etc/ && echo "   restored: $f"
    done
    for d in checkpoints netstate bird-backup db; do
        if [ -d "$BAK/etc/$d" ]; then
            cp -a "$BAK/etc/$d/." "/opt/titian/etc/$d/" 2>/dev/null || true
            echo "   restored: $d/ ($(ls "$BAK/etc/$d" 2>/dev/null | wc -l) items)"
        fi
    done
    echo "   .bak: $BAK"
else
    echo "   (no .bak — fresh install, no previous state)"
fi

# --- 4. restart service + smoke test ---
echo "-- [4/5] restarting titian.service + smoke test --"
systemctl restart titian.service || { echo "Error: titian.service restart failed" >&2; systemctl status titian.service --no-pager >&2 | head -20; exit 2; }
sleep 2
[ -S /tmp/konfd.socket ] || { echo "Error: konfd socket did not appear" >&2; exit 2; }
echo "show interfaces" | /usr/local/bin/titian 2>&1 | head -12
for f in conf-fw.xml conf-layer2.xml conf-services.xml conf-if-vxlan.xml conf-bras.xml en-show-if-vxlan.xml en-checkpoint.xml en-rename.xml; do
    [ -f "/opt/titian/etc/clish-en/$f" ] || { echo "Error: new tree file missing: $f" >&2; exit 2; }
done
for f in titian-checkpoint.sh titian-fw.sh titian-rename.sh titian-sysctl.sh titian-tune.sh titian-tune-recommend.sh titian-vxlan.sh titian-bras.sh titian-birdc.sh titian-bridge.sh titian-show-config.sh titian-protocol.sh titian-bgp.sh titian-ospf.sh titian-rip.sh titian-bfd.sh titian-babel.sh titian-direct.sh titian-pipe.sh titian-l3vpn.sh titian-mrt.sh titian-bmp.sh titian-aggregator.sh titian-radv.sh titian-rpki.sh titian-global.sh titian-static.sh titian-frr.sh titian-wireguard.sh titian-traffic-shape.sh titian-monitoring.sh titian-cgnat.sh titian-snmp.sh titian-hotspot.sh titian-services.sh titian-update.sh titian-cloud-image.sh; do
    [ -x "/opt/titian/sbin/$f" ] || { echo "Error: new sbin file missing: $f" >&2; exit 2; }
done
for f in titian-api.py isolir-web.py titian-layer2.py titian-hotspot-portal.py titian-services.py titian-dhcprelay.py titian-dhcpv6.py titian-flowd.py; do
    [ -x "/opt/titian/sbin/$f" ] || { echo "Error: new sbin file missing: $f" >&2; exit 2; }
done
for f in titian-api.service titian-isolir-web.service titian-hotspot.service titian-dhcprelay.service titian-dhcpv6.service titian-dns-cache.service titian-flow.service; do
    [ -f "/etc/systemd/system/$f" ] || { echo "Error: new unit missing: $f" >&2; exit 2; }
done
echo "-- new tree + sbin ($VERSION) verified live"

# --- 5. stage the .deb from SOURCE ---
echo "-- [5/5] staging .deb from source -> dpkg-deb --build --"
STAGE="$BUILD/deb/titian"
rm -rf "$BUILD/deb"
mkdir -p "$STAGE/DEBIAN" \
    "$STAGE/opt/titian/bin" "$STAGE/opt/titian/lib" \
    "$STAGE/opt/titian/etc/clish" "$STAGE/opt/titian/etc/clish-en" \
    "$STAGE/opt/titian/etc/bird.d" "$STAGE/opt/titian/etc/db" \
    "$STAGE/opt/titian/etc/bird-backup" "$STAGE/opt/titian/etc/netstate" \
    "$STAGE/opt/titian/etc/checkpoints" "$STAGE/opt/titian/sbin" \
    "$STAGE/usr/local/bin" "$STAGE/etc/systemd/system" "$STAGE/etc/logrotate.d"
# klish runtime (bin + .so libs only; no include/, .a, .la)
cp -a /opt/titian/bin/* "$STAGE/opt/titian/bin/"
cp -a /opt/titian/lib/*.so* "$STAGE/opt/titian/lib/"
rm -f "$STAGE/opt/titian/lib/"*.a "$STAGE/opt/titian/lib/"*.la
# tree (same list as the installer: COMMON + LINUX_ONLY + tree-nonroot)
COMMON="bird.xml common.xml conf-fw.xml conf-layer2.xml conf-services.xml conf-route6.xml conf-serv-ssh.xml conf-sys-dns.xml conf-sys.xml configure-mode.xml en-checkpoint.xml en-rename.xml en-show.xml en-show-hw.xml enable-mode.xml ping.xml startup.xml types.xml types-dev.xml types-ip6.xml"
LINUX_ONLY="conf-if-bond.xml conf-if-eth.xml conf-if-eth-opt.xml conf-if-lo.xml conf-if-vlan.xml conf-if-vxlan.xml conf-route.xml conf-bras.xml en-show-if-vlan.xml en-show-if-bond.xml en-show-if-vxlan.xml"
for f in $COMMON $LINUX_ONLY; do
    cp "$SRC/tree/$f" "$STAGE/opt/titian/etc/clish-en/$f" || { echo "Error: copy tree $f" >&2; exit 2; }
done
for f in "$SRC"/tree-nonroot/*.xml; do
    cp "$f" "$STAGE/opt/titian/etc/clish/" || { echo "Error: copy tree-nonroot $f" >&2; exit 2; }
done
# sbin (from source, not live — so the package stays clean of .bak files)
for f in "$SRC"/sbin/titian-*.sh; do
    cp "$f" "$STAGE/opt/titian/sbin/" || { echo "Error: copy sbin $f" >&2; exit 2; }
done
for f in ether_tools.sh drivers.sh set_irq_affinity.sh udev_generator.sh; do
    [ -f "$SRC/sbin/$f" ] && cp "$SRC/sbin/$f" "$STAGE/opt/titian/sbin/"
done
chmod 755 "$STAGE"/opt/titian/sbin/*.sh "$STAGE"/opt/titian/bin/*
# Python helpers (not *.sh, so the glob above misses them — copy explicit,
# same as the installer does): titian-api daemon + isolir web.
for f in titian-api.py isolir-web.py titian-layer2.py titian-hotspot-portal.py titian-services.py titian-dhcprelay.py titian-dhcpv6.py titian-flowd.py; do
    [ -f "$SRC/sbin/$f" ] && cp "$SRC/sbin/$f" "$STAGE/opt/titian/sbin/" || { echo "Error: copy sbin $f" >&2; exit 2; }
done
chmod 755 "$STAGE"/opt/titian/sbin/*.py
# bird.d + seed
for f in "$SRC"/bird.d/*.conf; do
    cp "$f" "$STAGE/opt/titian/etc/bird.d/" || { echo "Error: copy bird.d $f" >&2; exit 2; }
done
cp "$SRC/debian/bird.conf.seed" "$STAGE/opt/titian/etc/bird.conf.seed"
# wrappers (from live — created by the installer, same values)
cp /usr/local/bin/titian "$STAGE/usr/local/bin/titian"
cp /usr/local/bin/titian-tune-recommend "$STAGE/usr/local/bin/titian-tune-recommend"
ln -sf titian "$STAGE/usr/local/bin/cli"
# service + logrotate (from debian/) + API/isolir units (from install/)
cp "$SRC/debian/titian.service" "$STAGE/etc/systemd/system/titian.service"
for f in titian-api.service titian-isolir-web.service titian-hotspot.service titian-dhcprelay.service titian-dhcpv6.service titian-dns-cache.service titian-flow.service; do
    cp "$SRC/install/systemd/$f" "$STAGE/etc/systemd/system/$f" || { echo "Error: copy unit $f" >&2; exit 2; }
done
cp "$SRC/debian/titian-bird" "$STAGE/etc/logrotate.d/titian-bird"
# DEBIAN metadata — only the binary stanza (dpkg-deb needs Package+Version;
# debian/control holds a Source + Package stanza for a source package)
awk '/^Package:/,0' "$SRC/debian/control" > "$STAGE/DEBIAN/control"
sed -i '0,/^Package: titian$/s//Package: titian\nVersion: '"$VERSION"'/' "$STAGE/DEBIAN/control"
grep -q "^Version: $VERSION\$" "$STAGE/DEBIAN/control" || { echo "Error: Version did not make it into DEBIAN/control" >&2; cat "$STAGE/DEBIAN/control" >&2; exit 2; }
# Maintainer lives in the Source stanza — also insert it into the binary stanza
sed -i '/^Version: '"$VERSION"'$/a Maintainer: Titian Project' "$STAGE/DEBIAN/control"
grep -q "^Maintainer: Titian Project\$" "$STAGE/DEBIAN/control" || { echo "Error: Maintainer did not make it into DEBIAN/control" >&2; exit 2; }
cp "$SRC/debian/postinst" "$STAGE/DEBIAN/postinst"
cp "$SRC/debian/prerm" "$STAGE/DEBIAN/prerm"
chmod 755 "$STAGE/DEBIAN/postinst" "$STAGE/DEBIAN/prerm"
printf '%s\n' "/etc/systemd/system/titian.service" "/etc/systemd/system/titian-api.service" "/etc/systemd/system/titian-isolir-web.service" "/etc/systemd/system/titian-hotspot.service" "/etc/systemd/system/titian-dhcprelay.service" "/etc/systemd/system/titian-dhcpv6.service" "/etc/systemd/system/titian-dns-cache.service" "/etc/systemd/system/titian-flow.service" "/etc/logrotate.d/titian-bird" > "$STAGE/DEBIAN/conffiles"
# build the .deb
dpkg-deb --build "$STAGE" "$OUT" || { echo "Error: dpkg-deb failed" >&2; exit 2; }
echo "== RESULT =="
ls -la "$OUT"
sha256sum "$OUT"
dpkg-deb --info "$OUT"
dpkg-deb --contents "$OUT" > "$BUILD/deb-contents.txt"
echo "files in .deb: $(wc -l < "$BUILD/deb-contents.txt")"
for f in conf-fw.xml conf-layer2.xml conf-services.xml conf-if-vxlan.xml conf-bras.xml en-show-if-vxlan.xml en-checkpoint.xml en-rename.xml titian-checkpoint.sh titian-fw.sh titian-rename.sh titian-sysctl.sh titian-tune.sh titian-tune-recommend.sh titian-vxlan.sh titian-bras.sh titian-birdc.sh titian-bridge.sh titian-show-config.sh titian-protocol.sh titian-bgp.sh titian-ospf.sh titian-rip.sh titian-bfd.sh titian-babel.sh titian-direct.sh titian-pipe.sh titian-l3vpn.sh titian-mrt.sh titian-bmp.sh titian-aggregator.sh titian-radv.sh titian-rpki.sh titian-global.sh titian-static.sh titian-frr.sh titian-wireguard.sh titian-traffic-shape.sh titian-monitoring.sh titian-cgnat.sh titian-snmp.sh titian-hotspot.sh titian-services.sh titian-update.sh titian-cloud-image.sh titian-api.py isolir-web.py titian-layer2.py titian-hotspot-portal.py titian-services.py titian-dhcprelay.py titian-dhcpv6.py titian-flowd.py titian-api.service titian-isolir-web.service titian-hotspot.service titian-dhcprelay.service titian-dhcpv6.service titian-dns-cache.service titian-flow.service; do
    grep -q "$f" "$BUILD/deb-contents.txt" && echo "   OK: $f" || { echo "   MISSING: $f" >&2; exit 2; }
done
echo "== BUILD DONE: $OUT =="
