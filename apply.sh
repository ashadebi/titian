#!/bin/sh
# apply.sh — pasang Titian/klish ke checkout BSDRP resmi.
#
# Cara pakai (dari branch ini):
#   git clone https://github.com/ocochard/BSDRP.git
#   git clone -b bsdrp https://github.com/ashadebi/titian.git bsdrp-titian
#   ./bsdrp-titian/apply.sh /path/ke/BSDRP
#
# Yang dilakukan:
#   1. Terapkan patches/bsdrp-titian.patch ke checkout BSDRP (git apply,
#      fallback: patch -p1). Patch ini hasil diff terhadap BSDRP resmi
#      HEAD c3d134a (23 Okt 2026) — 12 file yang diubah.
#   2. Salin isi files/ ke checkout BSDRP (9 file baru: port net/titian,
#      pf.conf, nfacctd, clear-logs, pkglist bird2/bird3, dsb).
#
# Aman diulang — patch yang sudah terpasang di-skip
# (dideteksi dari marker net/titian di pkglist.common), file disalin ulang
# dengan isi yang sama. Keluar 1 bila ada langkah yang gagal.
#
# TIDAK menyentuh: repo BSDRP resmi (hanya checkout lokal yang ditunjuk),
# tidak build, tidak dd, tidak mengubah branch titian mana pun.

set -u

die() { echo "apply.sh: ERROR: $*" >&2; exit 1; }
info() { echo "apply.sh: $*"; }

[ $# -eq 1 ] || die "use: $0 /path/to/checkout-BSDRP"
BSDRP=$1

# --- resolve direktori skrip ini (root branch bsdrp-titian) ---
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || die "cannot resolve directory skrip"
PATCH="$SCRIPT_DIR/patches/bsdrp-titian.patch"
FILES_DIR="$SCRIPT_DIR/files"
[ -f "$PATCH" ] || die "patch not found: $PATCH"
[ -d "$FILES_DIR" ] || die "directory files/ not found: $FILES_DIR"

# --- validasi checkout BSDRP ---
[ -d "$BSDRP" ] || die "checkout BSDRP does not exist: $BSDRP"
[ -f "$BSDRP/Makefile" ] || die "$BSDRP not checkout BSDRP (Makefile does not exist)"
[ -d "$BSDRP/BSDRP" ] || die "$BSDRP not checkout BSDRP (dir BSDRP/ no)"
[ -d "$BSDRP/poudriere.etc" ] || die "$BSDRP not checkout BSDRP (dir poudriere.etc/ no)"
[ -d "$BSDRP/.git" ] || die "$BSDRP not repo git (requires .git for git apply)"
BSDRP=$(CDPATH= cd -- "$BSDRP" && pwd) || die "cannot resolve path BSDRP"
info "checkout BSDRP: $BSDRP"
info "source patch: $SCRIPT_DIR"

# --- langkah 1: terapkan patch ---
MARKER_FILE="$BSDRP/poudriere.etc/poudriere.d/BSDRP-pkglist.common"
if grep -q "net/titian" "$MARKER_FILE" 2>/dev/null; then
    info "patch already installed (net/titian exists in BSDRP-pkglist.common) — skip step 1"
else
    info "menerapkan patch (12 file) ..."
    cd "$BSDRP" || die "cannot cd to $BSDRP"
    if git apply --check "$PATCH" 2>/tmp/apply-git-check.err; then
        git apply "$PATCH" || die "git apply failed (see error above)"
        info "patch applied via git apply"
    else
        info "git apply --check failed, try fallback patch -p1 ..."
        if command -v patch >/dev/null 2>&1 && patch -p1 --dry-run < "$PATCH" >/dev/null 2>&1; then
            patch -p1 < "$PATCH" || die "patch -p1 failed"
            info "patch applied via patch -p1"
        else
            cat /tmp/apply-git-check.err >&2
            die "patch cannot applied (not checkout BSDRP HEAD c3d134a? or already dimodifikasi?). Check error above."
        fi
    fi
    grep -q "net/titian" "$MARKER_FILE" || die "verification failed: net/titian does not exist in BSDRP-pkglist.common after patch"
    info "verification patch OK (net/titian exists in pkglist.common)"
fi

# --- langkah 2: salin file baru (files/) ---
info "copy new file (9 file) from files/ ..."
cp -R "$FILES_DIR/"* "$BSDRP"/ || die "failed copy files/ to $BSDRP"
for f in \
    "BSDRP/patches/ports.titian.shar" \
    "BSDRP/Files/etc/pf.conf" \
    "BSDRP/Files/usr/local/etc/nfacctd.conf" \
    "BSDRP/Files/usr/local/etc/rc.d/nfacctd" \
    "BSDRP/Files/usr/local/etc/newsyslog.conf.d/nfacctd" \
    "BSDRP/Files/usr/local/sbin/clear-logs" \
    "BSDRP/Files/usr/local/share/info/.keep" \
    "poudriere.etc/poudriere.d/BSDRP-pkglist.bird2" \
    "poudriere.etc/poudriere.d/BSDRP-pkglist.bird3"
do
    [ -f "$BSDRP/$f" ] || die "verification failed: $f does not exist after copying"
done
info "verification new file OK (9/9 exists)"

# --- ringkasan ---
info "DONE. BSDRP checkout status:"
cd "$BSDRP" && git status --short | sed 's/^/  /'
info "Continue: build image as usual (see docs/INSTALL.md)."
