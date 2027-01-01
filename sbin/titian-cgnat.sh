#!/bin/sh
# TITIAN CGNAT deterministic port-block allocation (RFC 6431 style).
# Thin wrapper: logic in titian-layer2.py (same directory).
PATH=/sbin:/usr/sbin:/bin:/usr/bin:/usr/local/sbin:/usr/local/bin
export PATH
DIR=$(cd "$(dirname "$0")" && pwd)
PY=$(command -v python3 || command -v python3.13 || command -v python3.12 || command -v python3.11)
[ -n "$PY" ] || { echo "Error: python3 not found" >&2; exit 33; }
exec "$PY" "$DIR/titian-layer2.py" cgnat "$@"
