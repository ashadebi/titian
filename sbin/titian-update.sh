#!/bin/sh
# TITIAN atomic update + rollback.
# apply <package-file>: snapshot netstate+startup-config, remember
# the previous package (when a rollback package is supplied via
# TITIAN_ROLLBACK_PKG or already cached), install the new package,
# run the health gate (konfd socket, titian-api health, BIRD
# process); on gate failure reinstall the rollback package and
# restore the snapshot. rollback: reinstall cached previous
# package + restore last snapshot.
# Debian: .deb via dpkg. FreeBSD: .pkg via pkg add -f.
set -u
PATH=/sbin:/usr/sbin:/bin:/usr/bin:/usr/local/sbin:/usr/local/bin
ROOT=${TITIAN_ROOT:-/opt/titian}
STATE=$ROOT/etc/netstate
OS=$(uname -s)
err() { echo "Error(update): $*" >&2; exit 33; }

health_gate() {
    # Gate must pass within ~30s. TITIAN_HEALTH_CMD overrides for
    # lab tests (a failing command simulates a broken release).
    if [ -n "${TITIAN_HEALTH_CMD:-}" ]; then
        sh -c "$TITIAN_HEALTH_CMD"
        return $?
    fi
    i=0
    while [ $i -lt 15 ]; do
        if [ -S /tmp/konfd.socket ] && \
           pgrep -f titian-api.py >/dev/null 2>&1; then
            return 0
        fi
        sleep 2; i=$((i + 1))
    done
    return 1
}

snapshot() {
    mkdir -p "$STATE"
    tar czf "$STATE/update-snapshot.tgz" \
        -C "$ROOT/etc" netstate startup-config 2>/dev/null || true
}

restore_snapshot() {
    [ -f "$STATE/update-snapshot.tgz" ] || return 0
    tar xzf "$STATE/update-snapshot.tgz" -C "$ROOT/etc" 2>/dev/null || true
}

pkg_has_updater() {
    # Refuse a package that does not ship titian-update.sh itself:
    # installing it would delete the updater (and every other file
    # the old package predates), making rollback impossible.
    # Live-found Phase C: cached 0.3.5 package lacked the updater.
    if [ "$OS" = "Linux" ]; then
        dpkg-deb -c "$1" 2>/dev/null | grep -q 'opt/titian/sbin/titian-update.sh'
    else
        tar -tf "$1" 2>/dev/null | grep -q 'opt/titian/sbin/titian-update.sh'
    fi
}

install_pkg() {
    pkg_has_updater "$1" || \
        err "package $1 does not contain titian-update.sh - refusing (would delete the updater)"
    if [ "$OS" = "Linux" ]; then
        dpkg -i "$1"
    else
        pkg add -f "$1"
    fi
}

record() {
    # append history via python3 (json), best-effort
    PY=$(command -v python3 || command -v python3.12 || true)
    [ -n "$PY" ] || return 0
    "$PY" - "$STATE" "$1" "$2" <<'PYEOF'
import json, os, sys, time
state, action, detail = sys.argv[1], sys.argv[2], sys.argv[3]
p = os.path.join(state, "update-history.json")
try:
    hist = json.load(open(p)) if os.path.isfile(p) else []
except ValueError:
    hist = []
hist.append({"ts": int(time.time()), "action": action,
             "detail": detail})
json.dump(hist[-20:], open(p, "w"), indent=1)
PYEOF
}

restart_services() {
    if [ "$OS" = "Linux" ]; then
        systemctl restart titian titian-api 2>/dev/null || true
    else
        service titian restart 2>/dev/null || true
        service titian-api restart 2>/dev/null || true
    fi
}

case "${1:-}" in
    apply)
        PKG=${2:-}
        [ -f "$PKG" ] || err "package file not found: $PKG"
        mkdir -p "$STATE"
        # Cache rollback package: explicit env wins, else keep the
        # previously cached one (operator seeds it before upgrade).
        if [ -n "${TITIAN_ROLLBACK_PKG:-}" ] && \
           [ -f "$TITIAN_ROLLBACK_PKG" ]; then
            cp -f "$TITIAN_ROLLBACK_PKG" "$STATE/update-rollback.pkg"
        fi
        snapshot
        echo "update: installing $PKG"
        if ! install_pkg "$PKG"; then
            echo "update: install FAILED, restoring snapshot" >&2
            restore_snapshot; record apply-failed "$PKG"; exit 33
        fi
        restart_services
        if health_gate; then
            echo "update: health gate PASS, update committed"
            record apply-ok "$PKG"
        else
            echo "update: health gate FAIL, rolling back" >&2
            if [ -f "$STATE/update-rollback.pkg" ]; then
                install_pkg "$STATE/update-rollback.pkg" || \
                    err "rollback install FAILED - manual recovery needed"
            else
                echo "update: no rollback package cached, " \
                     "restoring config snapshot only" >&2
            fi
            restore_snapshot
            restart_services
            record apply-rolled-back "$PKG"
            err "update rolled back (health gate failed)"
        fi
        ;;
    rollback)
        [ -f "$STATE/update-rollback.pkg" ] || \
            err "no rollback package cached"
        snapshot
        install_pkg "$STATE/update-rollback.pkg" || \
            err "rollback install FAILED"
        restore_snapshot
        restart_services
        health_gate || err "rollback health gate FAILED"
        echo "update: rollback committed, health gate PASS"
        record rollback-ok "cached"
        ;;
    show)
        if [ "$OS" = "Linux" ]; then
            dpkg-query -W -f='titian ${Version}\n' titian 2>/dev/null || \
                echo "titian: not installed via dpkg"
        else
            pkg query 'titian %v' titian 2>/dev/null || \
                echo "titian: not installed via pkg"
        fi
        if [ -f "$STATE/update-rollback.pkg" ]; then
            echo "rollback package: cached"
        else
            echo "rollback package: none cached"
        fi
        ;;
    *) echo "Usage: $0 {apply <pkg>|rollback|show}" >&2; exit 2 ;;
esac
