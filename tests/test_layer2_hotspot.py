#!/usr/bin/env python3
"""Layer 2 captive-portal mock tests (no root, no live firewall)."""
import hashlib
import importlib.util
import os
import socket
import struct
import tempfile
import threading
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_helper(state_dir):
    os.environ["TITIAN_STATE_DIR"] = state_dir
    os.environ["TITIAN_SKIP_APPLY"] = "1"
    os.environ["TITIAN_SKIP_SERVICE"] = "1"
    os.environ["TITIAN_SKIP_IFACE_CHECK"] = "1"
    spec = importlib.util.spec_from_file_location(
        "titian_layer2", os.path.join(REPO, "sbin", "titian-layer2.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Hotspot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = load_helper(self.tmp.name)
        m = self.m
        m.hotspot_add_profile(["umum", "10000", "5000", "3600", "600"])
        m.hotspot_set_server(["eth2", "10.10.10.0/24", "10.10.10.1",
                              "10.10.10.10-10.10.10.200", "1.1.1.1",
                              "eth1"])
        m.hotspot_add_walled(["payment.example.net"])
        m.hotspot_add_user(["budi", "rahasia", "umum"])
        m.hotspot_add_voucher(["VOUCHER1", "umum"])
        m.hotspot_enable([])

    def tearDown(self):
        self.tmp.cleanup()

    def test_login_local_and_kick(self):
        m = self.m
        sess = m.hotspot_login("budi", "rahasia", "", "10.10.10.50",
                               "aa:bb:cc:dd:ee:01")
        self.assertEqual(sess["profile"], "umum")
        self.assertEqual(sess["download_kbps"], 10000)
        with self.assertRaises(m.L2Error):
            m.hotspot_login("budi", "salah", "", "10.10.10.51",
                            "aa:bb:cc:dd:ee:02")
        victim = m.hotspot_kick("10.10.10.50")
        self.assertEqual(victim["user"], "budi")
        self.assertEqual(m.hotspot_sessions(), [])

    def test_voucher_single_device(self):
        m = self.m
        m.hotspot_login("", "", "VOUCHER1", "10.10.10.60",
                        "aa:bb:cc:dd:ee:03")
        with self.assertRaises(m.L2Error):
            m.hotspot_login("", "", "VOUCHER1", "10.10.10.61",
                            "aa:bb:cc:dd:ee:04")

    def test_session_and_idle_expiry(self):
        m = self.m
        sess = m.hotspot_login("budi", "rahasia", "", "10.10.10.50",
                               "aa:bb:cc:dd:ee:01")
        now = sess["started"]
        kept, dropped = m.hotspot_prune_sessions(now=now + 601)
        self.assertEqual((len(kept), len(dropped)), (0, 1))  # idle 600
        sess = m.hotspot_login("budi", "rahasia", "", "10.10.10.50",
                               "aa:bb:cc:dd:ee:01")
        sess["last_seen"] = sess["started"] + 3599
        m._write_sessions([sess])
        kept, dropped = m.hotspot_prune_sessions(
            now=sess["started"] + 3601)
        self.assertEqual((len(kept), len(dropped)), (0, 1))  # session

    def test_renderers_and_dnsmasq(self):
        m = self.m
        m.hotspot_login("budi", "rahasia", "", "10.10.10.50",
                        "aa:bb:cc:dd:ee:01")
        sets = m.render_nft("sets")
        self.assertTrue(any("hotspot_auth" in ln and
                            "10.10.10.50 . aa:bb:cc:dd:ee:01" in ln
                            for ln in sets))
        pre = m.render_nft("prerouting")
        self.assertTrue(any("dnat ip to 10.10.10.1:8880" in ln
                            and "!= @hotspot_auth" in ln for ln in pre))
        fwd = m.render_nft("forward")
        self.assertTrue(any("limit rate over 625 kbytes/second" in ln
                            for ln in fwd))  # upload 5000 kbps / 8
        self.assertTrue(any("limit rate over 1250 kbytes/second" in ln
                            for ln in fwd))  # download 10000 / 8
        self.assertTrue(any(ln.endswith("ip saddr 10.10.10.0/24 drop")
                            for ln in fwd))
        pf_nat = m.render_pf("nat")
        self.assertTrue(any("!<titian_hotspot_auth>" in ln
                            for ln in pf_nat))
        pf_filter = m.render_pf("filter")
        self.assertTrue(any("dnpipe" in ln for ln in pf_filter))
        conf = m.dnsmasq_render(m.hotspot_state())
        self.assertIn("dhcp-range=10.10.10.10,10.10.10.200", conf)
        self.assertIn("server=1.1.1.1", conf)
        self.assertTrue(m.has_state())

    def test_radius_auth_mock(self):
        # Fake UDP socket (sandbox blocks real UDP): capture the
        # Access-Request, answer Access-Accept + Session-Timeout
        # 1800 + WISPr bandwidth-down 20M, verify authenticator math.
        m = self.m
        secret = "s3cret"
        captured = {}

        class FakeSock(object):
            def __init__(self, *a):
                pass

            def settimeout(self, t):
                pass

            def connect(self, addr):
                captured["connect"] = addr

            def getsockname(self):
                return ("192.0.2.1", 0)

            def sendto(self, packet, addr):
                captured["packet"] = packet
                captured["addr"] = addr

            def recvfrom(self, n):
                data = captured["packet"]
                code, ident, length = struct.unpack(">BBH", data[:4])
                assert code == 1  # Access-Request
                req_auth = data[4:20]

                def attr(t, v):
                    return struct.pack("BB", t, len(v) + 2) + v
                wispr = struct.pack(">IBB", 14122, 7, 6) + struct.pack(
                    ">I", 20000000)
                attrs = attr(27, struct.pack(">I", 1800)) + attr(26, wispr)
                header = struct.pack(">BBH", 2, ident, 20 + len(attrs))
                resp_auth = hashlib.md5(header + req_auth + attrs
                                        + secret.encode()).digest()
                return header + resp_auth + attrs, captured["addr"]

            def close(self):
                pass

        real_socket = m.socket.socket
        m.socket.socket = FakeSock
        try:
            m.hotspot_set_radius(["192.0.2.53", "1812", secret])
            sess = m.hotspot_login("radiususer", "pw", "", "10.10.10.70",
                                   "aa:bb:cc:dd:ee:05")
        finally:
            m.socket.socket = real_socket
        self.assertEqual(sess["auth"], "radius")
        self.assertEqual(sess["download_kbps"], 20000)
        self.assertEqual(sess["expires"] - sess["started"], 1800)

    def test_portal_http_flow(self):
        # Real portal handler on an ephemeral localhost port.
        import http.client
        from http.server import ThreadingHTTPServer
        spec = importlib.util.spec_from_file_location(
            "titian_hotspot_portal",
            os.path.join(REPO, "sbin", "titian-hotspot-portal.py"))
        portal = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(portal)
        server = ThreadingHTTPServer(("127.0.0.1", 0), portal.Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever,
                                  daemon=True)
        thread.start()
        try:
            def req(method, path, body=None):
                conn = http.client.HTTPConnection("127.0.0.1", port,
                                                  timeout=5)
                conn.request(method, path, body=body,
                             headers={"Content-Type":
                                      "application/x-www-form-urlencoded"})
                resp = conn.getresponse()
                data = resp.read().decode()
                conn.close()
                return resp.status, resp.getheader("Location"), data
            # Captive probe unauthenticated -> redirect to login.
            status, loc, _ = req("GET", "/generate_204")
            self.assertEqual((status, loc), (302, "/login"))
            status, _, body = req("GET", "/login")
            self.assertEqual(status, 200)
            self.assertIn("Nama pengguna", body)
            import re as _re
            csrf = _re.search(r'name="csrf" value="([0-9a-f]+)"',
                              body).group(1)
            status, _, body = req(
                "POST", "/login",
                "csrf=%s&username=budi&password=rahasia" % csrf)
            self.assertEqual(status, 200)
            self.assertIn("Terhubung sebagai", body)
            # Probe now answers 204; status page shows the session.
            status, _, _ = req("GET", "/generate_204")
            self.assertEqual(status, 204)
            status, _, body = req("GET", "/status")
            self.assertIn("budi", body)
            status, _, body = req("POST", "/logout", "csrf=%s" % csrf)
            self.assertIn("sudah keluar", body)
            status, loc, _ = req("GET", "/generate_204")
            self.assertEqual((status, loc), (302, "/login"))
        finally:
            server.shutdown()

    def test_secrets_not_in_config(self):
        conf = open(os.path.join(self.tmp.name, "hotspot.conf")).read()
        self.assertNotIn("rahasia", conf)
        self.assertNotIn("VOUCHER1", conf)
        sec = open(os.path.join(self.tmp.name,
                                "hotspot-secrets.conf")).read()
        self.assertNotIn("rahasia", sec)  # hashed


if __name__ == "__main__":
    unittest.main()
