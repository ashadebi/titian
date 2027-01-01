#!/bin/sh
# TITIAN cloud image builder: cloud-init seed ISO (+ optional
# base-image copy) for a fresh Titian VM. No credential is baked
# in: the seed creates user `lab` with sudo and ssh_pwauth off;
# operator injects their SSH key via --ssh-key (public key only).
# Usage:
#   titian-cloud-image.sh seed <outdir> [ssh-pubkey-file]
#   titian-cloud-image.sh iso <seeddir> <out.iso>
#   titian-cloud-image.sh image <base.qcow2> <out.qcow2> <seed.iso>
# Seed content comes from netstate cloud config (CLI: configure >
# cloud) via titian-services.py cloud seed.
set -eu
PATH=/sbin:/usr/sbin:/bin:/usr/bin:/usr/local/sbin:/usr/local/bin
DIR=$(cd "$(dirname "$0")" && pwd)
PY=$(command -v python3 || command -v python3.13 || \
     command -v python3.12 || command -v python3.11)
err() { echo "Error(cloud): $*" >&2; exit 33; }

case "${1:-}" in
    seed)
        OUT=${2:-}; KEY=${3:-}
        [ -n "$OUT" ] || err "usage: seed <outdir> [ssh-pubkey-file]"
        "$PY" "$DIR/titian-services.py" cloud seed "$OUT"
        if [ -n "$KEY" ]; then
            [ -f "$KEY" ] || err "ssh key file not found: $KEY"
            PUB=$(cat "$KEY")
            # Append authorized key for lab user (public key only).
            printf '    ssh_authorized_keys:\n      - %s\n' "$PUB" \
                >> "$OUT/user-data.tmp"
            # Insert before runcmd: rebuild user-data in order.
            awk '/^ssh_pwauth:/{while((getline line < "'"$OUT"'/user-data.tmp")>0) print line} {print}' \
                "$OUT/user-data" > "$OUT/user-data.new"
            mv "$OUT/user-data.new" "$OUT/user-data"
            rm -f "$OUT/user-data.tmp"
        fi
        echo "cloud: seed ready in $OUT"
        ls -la "$OUT"
        ;;
    iso)
        SEED=${2:-}; ISO=${3:-}
        [ -d "$SEED" ] && [ -n "$ISO" ] || err "usage: iso <seeddir> <out.iso>"
        if command -v cloud-localds >/dev/null 2>&1; then
            cloud-localds "$ISO" "$SEED/user-data" "$SEED/meta-data" \
                --network-config="$SEED/network-config"
        elif command -v genisoimage >/dev/null 2>&1; then
            genisoimage -output "$ISO" -volid cidata -joliet -rock \
                "$SEED/user-data" "$SEED/meta-data" \
                "$SEED/network-config"
        elif command -v xorriso >/dev/null 2>&1; then
            xorriso -as mkisofs -output "$ISO" -volid cidata \
                -joliet -rock "$SEED/user-data" "$SEED/meta-data" \
                "$SEED/network-config"
        else
            err "need cloud-localds, genisoimage, or xorriso"
        fi
        echo "cloud: seed ISO $ISO"
        ;;
    image)
        BASE=${2:-}; OUT=${3:-}; SEEDISO=${4:-}
        [ -f "$BASE" ] && [ -n "$OUT" ] || \
            err "usage: image <base.qcow2> <out.qcow2> [seed.iso]"
        command -v qemu-img >/dev/null 2>&1 || err "need qemu-img"
        qemu-img convert -O qcow2 "$BASE" "$OUT"
        echo "cloud: image $OUT (attach seed ISO ${SEEDISO:-<none>} " \
             "as cdrom on first boot; cloud-init sets hostname/mgmt)"
        qemu-img info "$OUT"
        ;;
    *) echo "Usage: $0 {seed|iso|image} ..." >&2; exit 2 ;;
esac
