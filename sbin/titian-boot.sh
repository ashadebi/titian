#!/bin/sh
# TITIAN Fase 1 — boot service: jalankan konfd (bila belum jalan)
# lalu replay startup-config gaya rtcli init-rtcli.
# Dipanggil systemd unit (Debian) / rc script (FreeBSD).
# POSIX sh.
ROOT=${TITIAN_ROOT:-/opt/titian}
BIN=$ROOT/bin
if [ ! -x "$BIN/konfd" ] && [ -x /usr/local/bin/konfd ]; then
    BIN=/usr/local/bin
fi
export LD_LIBRARY_PATH=$ROOT/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
export PATH=/sbin:/usr/sbin:/bin:/usr/bin:/usr/local/sbin:/usr/local/bin:$BIN
PIDFILE=/var/run/titian-konfd.pid
SOCKFILE=/tmp/konfd.socket
LOG=/var/log/titian-konfd.log

# bersihkan pid/socket basi (boot tidak bersih sebelumnya)
if [ -f "$PIDFILE" ]; then
    oldpid=$(cat "$PIDFILE" 2>/dev/null)
    if [ -n "$oldpid" ] && kill -0 "$oldpid" 2>/dev/null; then
        echo "konfd already running (pid $oldpid)"
    else
        rm -f "$PIDFILE" "$SOCKFILE"
    fi
fi
if [ ! -f "$PIDFILE" ]; then
    [ -S "$SOCKFILE" ] && rm -f "$SOCKFILE"
    # konfd klish 2.x: daemon socket default /tmp/konfd.socket
    "$BIN/konfd" >>"$LOG" 2>&1 &
    # tunggu socket maksimal ~10 detik
    i=0
    while [ ! -S "$SOCKFILE" ] && [ "$i" -lt 20 ]; do
        sleep 0.5
        i=$((i + 1))
    done
    # konfd menulis pidfile-nya sendiri (/var/run/konfd.pid klish);
    # salin ke pidfile titian bila ada
    if [ -f /var/run/konfd.pid ]; then
        cp -f /var/run/konfd.pid "$PIDFILE" 2>/dev/null || true
    fi
    if [ ! -S "$SOCKFILE" ]; then
        echo "WARNING: konfd socket did not appear; see $LOG" >&2
    fi
fi

# FreeBSD: pastikan modul vxlan termuat SEBELUM replay, agar replay
# baris `interface vxlan` tidak gagal karena if_vxlan belum ada.
# (loader.conf if_vxlan_load="YES" ditulis saat create; kldload di sini
# menutup celah bila loader.conf belum sempat ditulis / modul tidak
# ter-load.) Best-effort: replay tetap jalan bila modul gagal.
if [ "$(uname -s)" = "FreeBSD" ]; then
    kldload if_vxlan 2>/dev/null || true
fi

# replay startup-config (bila ada) — idempotent (replace semantics).
# -l (lockless): restart service bisa dipicu dari CLI ACTION
# (rollback) yang memegang /tmp/clish.lock; tanpa -l replay gagal
# "Can't get lock" dan tree konfd tinggal kosong (hanya stempel).
if [ -f "$ROOT/etc/startup-config" ]; then
    "$BIN/clish" -l -x "$ROOT/etc/clish-en" -w configure-view "$ROOT/etc/startup-config" 2>&1 | tee /var/log/titian-replay.log
fi

# jaring pengaman tuning: terapkan ulang nilai .tuning yang tercatat
# (best-effort, idempotent, tidak pernah menggagalkan boot). Ini
# menutup celah bila replay baris view `options` (nested) gagal, dan
# menerapkan tuning yang tercatat di cermin meski belum sempat `save`.
if [ -x "$ROOT/sbin/titian-tune.sh" ]; then
    "$ROOT/sbin/titian-tune.sh" apply-all 2>/dev/null || true
fi

# jaring pengaman bond: pasang ulang slave bond yang tercatat.
# Replay menempelkan slave, tapi sync tuning sesudahnya memicu
# reconfigure networkd yang melepas slave (bond titian bukan NetDev
# networkd, jadi networkd tidak mempertahankan master-nya). Langkah
# ini jalan PALING AKHIR, sesudah semua reload, sehingga tidak ada
# lagi reconfigure yang bisa melepasnya.
if [ -x "$ROOT/sbin/titian-persist.sh" ]; then
    "$ROOT/sbin/titian-persist.sh" apply-bond 2>/dev/null || true
fi

# jaring pengaman vxlan: bangun ulang vxlan yang tercatat di netstate
# tapi interfacenya hilang (replay gagal untuk seksi itu). No-op bila
# replay berhasil. Jalan sesudah apply-bond; vxlan bukan slave bond,
# jadi urutan terhadap reload networkd aman.
if [ -x "$ROOT/sbin/titian-vxlan.sh" ]; then
    "$ROOT/sbin/titian-vxlan.sh" apply-all 2>/dev/null || true
fi

# jaring pengaman firewall: rebuild backend penuh dari netstate
# (flush + generate). Ini JUGA yang membuat rollback checkpoint benar
# untuk firewall: restore netstate titik + restart -> apply ini
# membuang rule live yang tidak ada di titik. No-op (tabel/anchor
# dibersihkan) bila netstate kosong. Jalan sebelum BRAS (bras butuh
# forwarding + masquerade sesudah firewall).
if [ -x "$ROOT/sbin/titian-fw.sh" ]; then
    "$ROOT/sbin/titian-fw.sh" apply-all 2>/dev/null || true
fi

# jaring pengaman BRAS: generate accel-ppp.conf + chap-secrets dari
# bras.conf, terapkan tabel nft titian-bras, start accel-pppd bila
# pppoe/ippoe di-enable. Best-effort, idempotent, tidak pernah
# menggagalkan boot. Jalan PALING AKHIR, sesudah fw apply-all (isolir
# butuh masquerade pool + ip_forward yang disetel di sini).
if [ -x "$ROOT/sbin/titian-bras.sh" ]; then
    "$ROOT/sbin/titian-bras.sh" apply-all 2>/dev/null || true
fi

# jaring pengaman bridge IPoE: pasang ulang member bridge tercatat
# (netstate/*.bridge) bila replay/tune/reload networkd melepasnya.
# Jalur utama adalah Bridge= + .netdev (networkd yang meng-enslave,
# tahan restart networkd — Layer 1 item 1); ini penutup celah
# seketika sesudah BRAS apply-all membuat bridge-nya.
if [ -x "$ROOT/sbin/titian-persist.sh" ]; then
    "$ROOT/sbin/titian-persist.sh" apply-bridge 2>/dev/null || true
fi

# Layer 2 safety nets: SNMP agent config + hotspot state re-applied
# from netstate (no-op when not configured; never fail boot).
if [ -x "$ROOT/sbin/titian-snmp.sh" ]; then
    "$ROOT/sbin/titian-snmp.sh" apply-all 2>/dev/null || true
fi
if [ -x "$ROOT/sbin/titian-hotspot.sh" ]; then
    # Loud on failure (missing interface etc.): log + stderr, but
    # never fail boot. Silent 2>/dev/null hid a dead hotspot.
    if ! "$ROOT/sbin/titian-hotspot.sh" apply-all >>/var/log/titian-hotspot-boot.log 2>&1; then
        echo "WARNING: hotspot apply-all FAILED at boot - see /var/log/titian-hotspot-boot.log" >&2
        echo "WARNING: hotspot apply-all FAILED at boot" >>/var/log/titian-hotspot-boot.log
    fi
fi
if [ -x "$ROOT/sbin/titian-services.sh" ]; then
    "$ROOT/sbin/titian-services.sh" all apply-all 2>/dev/null || true
fi
exit 0
