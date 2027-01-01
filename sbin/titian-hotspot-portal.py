#!/usr/bin/env python3
# TITIAN captive-portal daemon: login page (username/password or
# voucher), status/logout, captive-detection probe answers, and the
# session/idle reaper. Binds only the hotspot gateway address.
# Auth/session/firewall logic lives in titian-layer2.py.
import hashlib
import hmac
import html
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "titian_layer2", os.path.join(HERE, "titian-layer2.py"))
L2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L2)

BOOT_SECRET = os.urandom(16)
PROBE_PATHS = ("/generate_204", "/gen_204", "/hotspot-detect.html",
               "/library/test/success.html", "/connecttest.txt",
               "/ncsi.txt", "/success.txt", "/canonical.html")


def csrf_token(ip):
    return hmac.new(BOOT_SECRET, ip.encode(), hashlib.sha256).hexdigest()[:32]


# Per-source login rate limit: credential/voucher guessing from one
# client must not hammer local auth or the RADIUS server.
LOGIN_MAX = 10
LOGIN_WINDOW = 60
_login_hits = {}
_login_lock = threading.Lock()


def login_rate_limited(ip, now=None):
    now = now or time.time()
    with _login_lock:
        hits = [t for t in _login_hits.get(ip, [])
                if now - t < LOGIN_WINDOW]
        if len(hits) >= LOGIN_MAX:
            _login_hits[ip] = hits
            return True
        hits.append(now)
        _login_hits[ip] = hits
        if len(_login_hits) > 4096:  # bound memory under spoofing
            for k in [k for k, v in _login_hits.items()
                      if not v or now - v[-1] >= LOGIN_WINDOW]:
                del _login_hits[k]
        return False


def _mac_from_neigh(out, ip, is_linux):
    """Exact-IP neighbor match. Substring matching picks the wrong
    client (10.10.10.5 inside 10.10.10.50) and binds the session /
    voucher to another device's MAC."""
    for ln in out.splitlines():
        toks = ln.split()
        if is_linux:
            # ip neigh: "<ip> dev <if> lladdr <mac> REACHABLE"
            if not toks or toks[0] != ip or "lladdr" not in toks:
                continue
            cand = toks[toks.index("lladdr") + 1]
        else:
            # arp -an: "? (<ip>) at <mac> on <if> ..."
            if "(%s)" % ip not in toks or "at" not in toks:
                continue
            cand = toks[toks.index("at") + 1]
        m = re.fullmatch(r"[0-9a-fA-F]{1,2}(?::[0-9a-fA-F]{1,2}){5}",
                         cand)
        if m:
            return ":".join("%02x" % int(part, 16)
                            for part in cand.split(":"))
    return ""


def client_mac(ip, iface):
    try:
        if L2.IS_LINUX:
            out = subprocess.run(["ip", "neigh", "show", ip, "dev", iface],
                                 capture_output=True, text=True,
                                 timeout=5).stdout
        else:
            out = subprocess.run(["arp", "-an"], capture_output=True,
                                 text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return _mac_from_neigh(out, ip, L2.IS_LINUX)


def session_for(ip, mac):
    kept, _ = L2.hotspot_prune_sessions()
    for s in kept:
        if s["ip"] == ip and (not mac or s.get("mac") in ("", mac)):
            return s
    return None


PAGE = """<!DOCTYPE html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TITIAN Hotspot</title>
<style>body{font-family:system-ui,sans-serif;margin:0;background:#fffafc;
color:#2b2b2b}main{max-width:420px;margin:8vh auto;padding:24px}
.card{background:#fff;border:1px solid #f3d7e4;border-radius:12px;
padding:20px}label{display:block;margin:14px 0 4px;font-weight:600}
input{width:100%;box-sizing:border-box;padding:10px;border:1px solid #ccc;
border-radius:8px}button{width:100%;margin-top:18px;padding:12px;
background:#d96ba0;color:#fff;border:0;border-radius:8px;font-size:16px}
.err{background:#fde8e8;border:1px solid #e5a3a3;padding:10px;
border-radius:8px}.muted{color:#777}</style></head>
<body><main><div class="card"><h1>TITIAN Hotspot</h1>%s</div>
<p class="muted">Masuk untuk mengakses internet.</p></main></body></html>"""


def login_form(ip, original, error=""):
    err = ('<p class="err">%s</p>' % html.escape(error)) if error else ""
    body = (err + '<form method="post" action="/login">'
            '<input type="hidden" name="csrf" value="%s">'
            '<input type="hidden" name="original" value="%s">'
            '<label>Nama pengguna<input name="username" '
            'autocomplete="username"></label>'
            '<label>Kata sandi<input type="password" name="password" '
            'autocomplete="current-password"></label>'
            '<label>atau kode voucher<input name="voucher"></label>'
            '<button type="submit">Masuk</button></form>'
            % (csrf_token(ip), html.escape(original, quote=True)))
    return PAGE.replace("%s", body, 1)


def status_page(sess, ip):
    mins = max(0, (sess.get("expires", 0) - int(time.time())) // 60) \
        if sess.get("expires") else None
    body = ('<p>Terhubung sebagai <b>%s</b> (profil %s).</p>'
            '<p>IP %s &middot; unduh %d kbps &middot; unggah %d kbps%s</p>'
            '<form method="post" action="/logout">'
            '<input type="hidden" name="csrf" value="%s">'
            '<button type="submit">Keluar</button></form>'
            % (html.escape(sess["user"]), html.escape(sess["profile"]),
               html.escape(sess["ip"]), sess["download_kbps"],
               sess["upload_kbps"],
               (" &middot; sisa sesi %d menit" % mins)
               if mins is not None else "", csrf_token(ip)))
    return PAGE.replace("%s", body, 1)


class Handler(BaseHTTPRequestHandler):
    server_version = "titian-hotspot"

    def log_message(self, fmt, *args):
        sys.stderr.write("hotspot-portal %s %s\n"
                         % (self.address_string(), fmt % args))

    def _send(self, code, body, ctype="text/html; charset=utf-8",
              extra=None):
        raw = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if raw:
            self.wfile.write(raw)

    def _client(self):
        st = L2.hotspot_state()
        iface = st["server"]["interface"] if st["server"] else ""
        ip = self.client_address[0]
        return ip, client_mac(ip, iface)

    def do_GET(self):
        path = urlparse(self.path).path
        ip, mac = self._client()
        sess = session_for(ip, mac)
        if path in PROBE_PATHS:
            if sess:
                # Authenticated: answer like the real probe target.
                if "204" in path:
                    self._send(204, b"")
                elif path.endswith(".txt"):
                    self._send(200, "success", "text/plain")
                else:
                    self._send(200, "<html><head><title>Success</title>"
                                    "</head><body>Success</body></html>")
            else:
                self._send(302, b"", extra={"Location": "/login"})
            return
        if path == "/logout":
            self._send(302, b"", extra={"Location": "/status"})
            return
        if sess and path in ("/", "/status", "/login"):
            self._touch(sess)
            self._send(200, status_page(sess, ip))
            return
        original = "http://%s%s" % (self.headers.get("Host", ""), self.path)
        self._send(200, login_form(ip, original))

    def _touch(self, sess):
        L2.hotspot_touch(sess["id"])

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send(400, PAGE.replace(
                "%s", "<p class='err'>Permintaan tidak valid.</p>", 1))
            return
        if length < 0 or length > 8192:
            self._send(413, PAGE.replace(
                "%s", "<p class='err'>Permintaan terlalu besar.</p>", 1))
            return
        form = parse_qs(self.rfile.read(length).decode(
            "utf-8", "replace"))
        ip, mac = self._client()
        if not hmac.compare_digest((form.get("csrf") or [""])[0],
                                   csrf_token(ip)):
            self._send(403, PAGE.replace("%s", "<p class='err'>Sesi formulir "
                                   "kedaluwarsa, muat ulang.</p>", 1))
            return
        if path == "/logout":
            L2.hotspot_logout(ip, mac)
            self._send(200, login_form(ip, "", "Anda sudah keluar."))
            return
        if path != "/login":
            self._send(404, PAGE.replace("%s", "<p>Tidak ditemukan.</p>", 1))
            return
        if login_rate_limited(ip):
            self._send(429, PAGE.replace(
                "%s", "<p class='err'>Terlalu banyak percobaan masuk, "
                "tunggu sebentar.</p>", 1),
                extra={"Retry-After": str(LOGIN_WINDOW)})
            return
        try:
            sess = L2.hotspot_login(
                (form.get("username") or [""])[0].strip(),
                (form.get("password") or [""])[0],
                (form.get("voucher") or [""])[0].strip(), ip, mac)
        except L2.L2Error as e:
            self._send(200, login_form(ip, "", str(e)))
            return
        original = (form.get("original") or [""])[0]
        if original.startswith("http://") and \
                L2.hotspot_state()["server"]["gateway"] not in original:
            self._send(302, b"", extra={"Location": original})
        else:
            self._send(200, status_page(sess, ip))


def nft_counter_bytes():
    """session-id -> forwarded bytes from nft rule counters (Linux)."""
    out = {}
    if not L2.IS_LINUX:
        return out
    try:
        p = subprocess.run(["nft", "-j", "list", "chain", "inet",
                            "titian", "forward"], capture_output=True,
                           text=True, timeout=10)
        data = json.loads(p.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return out
    for entry in data.get("nftables", []):
        rule = entry.get("rule") or {}
        comment = rule.get("comment") or ""
        m = re.match(r"hotspot-([0-9a-f]+)$", comment)
        if not m:
            continue
        for expr in rule.get("expr", []):
            counter = expr.get("counter") or {}
            if "bytes" in counter:
                out[m.group(1)] = counter["bytes"]
    return out


def pf_counter_bytes():
    """session-ip -> bytes from pf per-session rule counters.

    Live FreeBSD proof (2027-01-01): the auth table lives in the
    titian anchor (pfctl without -a titian: "Table does not exist")
    and table -v carries no byte counters at all. The counters are
    on the per-session pass rules in `pfctl -a titian -s rules -v`:
        pass in quick on epair0a inet from 10.10.20.89 to any ... dnpipe N
          [ Evaluations: .. Packets: 3 Bytes: 252 States: 1 ]
    Sum in+out rule bytes per session IP."""
    out = {}
    if L2.IS_LINUX:
        return out
    try:
        p = subprocess.run(["pfctl", "-a", "titian", "-s", "rules",
                            "-v"], capture_output=True, text=True,
                           timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return out
    cur = None
    for ln in p.stdout.splitlines():
        m = re.search(r"\b(?:from|to) (\d+\.\d+\.\d+\.\d+)\b", ln)
        if ln.startswith("pass ") and m:
            cur = m.group(1)
            continue
        m = re.search(r"Bytes:\s*(\d+)", ln)
        if cur and m:
            out[cur] = out.get(cur, 0) + int(m.group(1))
            cur = None
    return out


def reaper():
    last_bytes = {}
    while True:
        time.sleep(30)
        try:
            counters = nft_counter_bytes()  # Linux: by session id
            pf_counters = pf_counter_bytes()  # FreeBSD: by client IP
            sessions = L2.hotspot_sessions()
            active = []
            for s in sessions:
                seen = counters.get(s["id"], pf_counters.get(s["ip"]))
                if seen is not None and seen != last_bytes.get(s["id"]):
                    last_bytes[s["id"]] = seen
                    active.append(s["id"])
            if active:
                L2.hotspot_refresh_last_seen(active)
                if L2.IS_LINUX:
                    # Extend auth-set element timeouts (idle
                    # deadline moved); without this an active
                    # client is cut when the old timeout fires.
                    L2.fw_apply()
            kept, dropped = L2.hotspot_prune_sessions()
            if dropped:
                sys.stderr.write("hotspot-portal: expired %d session(s)\n"
                                 % len(dropped))
                L2.fw_apply()
        except Exception as e:  # reaper must never kill the portal
            sys.stderr.write("hotspot-portal reaper: %s\n" % e)


def main():
    st = L2.hotspot_state()
    if not st["enabled"] or not st["server"]:
        print("titian-hotspot-portal: hotspot not enabled, exiting",
              file=sys.stderr)
        return 0
    gw = st["server"]["gateway"]
    threading.Thread(target=reaper, daemon=True).start()
    server = ThreadingHTTPServer((gw, L2.HOTSPOT_PORTAL_PORT), Handler)
    print("titian-hotspot-portal: http://%s:%d/" % (gw,
          L2.HOTSPOT_PORTAL_PORT), file=sys.stderr)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
