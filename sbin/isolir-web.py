#!/usr/bin/env python3
"""Isolir web lab (Titian BRAS T6) — HTTP/1.0, connection-close.

Alasan: python http.server default HTTP/1.1 keep-alive membuat
RouterOS /tool fetch di CHR menggantung di 'status: connecting'
(request GET tercatat 200 di log, tapi fetch tidak pernah selesai —
fetch menunggu EOF/close). HTTP/1.0 menutup koneksi sesudah respons.
"""
import functools
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

class Handler(SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

if __name__ == "__main__":
    h = functools.partial(Handler, directory="/opt/titian/isolir")
    ThreadingHTTPServer(("10.99.44.1", 80), h).serve_forever()
