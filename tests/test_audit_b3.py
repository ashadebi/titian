#!/usr/bin/env python3
"""Audit B3 regression tests: hotspot race/voucher, CGNAT caps,
captive expiry, portal guards, BRAS shell, flowd BPF, unit exits."""
import hashlib
import http.client
import importlib.util
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(name, rel, state_dir):
    os.environ["TITIAN_STATE_DIR"] = state_dir
    os.environ["TITIAN_SKIP_APPLY"] = "1"
    os.environ["TITIAN_SKIP_SERVICE"] = "1"
    os.environ["TITIAN_SKIP_IFACE_CHECK"] = "1"
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(REPO, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Layer2B3(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = load("titian_layer2_b3", "sbin/titian-layer2.py",
                      self.tmp.name)
        m = self.m
        m.hotspot_add_profile(["umum", "10000", "5000", "3600", "600"])
        m.hotspot_set_server(["eth2", "10.10.10.0/24", "10.10.10.1",
                              "10.10.10.10-10.10.10.200", "1.1.1.1",
                              "eth1"])
        m.hotspot_add_user(["budi", "rahasia", "umum"])
        m.hotspot_add_voucher(["VOUCHER1", "umum"])
        m.hotspot_enable([])

    def tearDown(self):
        self.tmp.cleanup()

    def test_voucher_rollback_on_fw_failure(self):
        m = self.m
        orig = m.fw_apply
        m.fw_apply = lambda: (_ for _ in ()).throw(
            m.L2Error("firewall apply FAILED"))
        try:
            with self.assertRaises(m.L2Error):
                m.hotspot_login("", "", "VOUCHER1", "10.10.10.60",
                                "aa:bb:cc:dd:ee:03")
        finally:
            m.fw_apply = orig
        # Not consumed, no session: another device can still use it.
        self.assertEqual(m.hotspot_sessions(), [])
        sess = m.hotspot_login("", "", "VOUCHER1", "10.10.10.61",
                               "aa:bb:cc:dd:ee:04")
        self.assertEqual(sess["auth"], "voucher")

    def test_voucher_concurrent_claim_one_winner(self):
        m = self.m
        results = []

        def attempt(mac, ip):
            try:
                m.hotspot_login("", "", "VOUCHER1", ip, mac)
                results.append("ok")
            except m.L2Error:
                results.append("err")
        threads = [threading.Thread(
            target=attempt,
            args=("aa:bb:cc:dd:ee:%02d" % i, "10.10.10.%d" % (60 + i)))
            for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count("ok"), 1)
        self.assertEqual(len(m.hotspot_sessions()), 1)

    def test_concurrent_write_lines_unique_tmp(self):
        m = self.m
        errs = []

        def w(n):
            try:
                for i in range(30):
                    m.write_lines("race.conf", ["w%d-%d" % (n, i)])
            except OSError as e:
                errs.append(e)
        ts = [threading.Thread(target=w, args=(n,)) for n in range(6)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(errs, [])
        self.assertEqual(len(m.read_lines("race.conf")), 1)
        leftovers = [f for f in os.listdir(self.tmp.name)
                     if f.endswith(".part")]
        self.assertEqual(leftovers, [])

    def test_cgnat_huge_pool_rejected_fast(self):
        m = self.m
        for cidr in ("0.0.0.0/0", "100.64.0.0/8", "100.64.0.0/16"):
            t0 = time.time()
            with self.assertRaises(m.L2Error):
                m.CgnatProfile("big", cidr, "203.0.113.1-203.0.113.1",
                               "in0", "out0", "auto", "1024-65535")
            self.assertLess(time.time() - t0, 1.0, cidr)

    def test_cgnat_total_cap_and_known_pool_overlap(self):
        m = self.m
        m.MAX_TOTAL_SUBSCRIBERS = 10
        try:
            with self.assertRaises(m.L2Error) as cm:
                m.cgnat_add(["a", "100.64.0.0/28",
                             "203.0.113.1-203.0.113.1", "in0", "out0",
                             "256", "1024-65535"])  # 14 subs > cap 10
            self.assertIn("max 10", str(cm.exception))
        finally:
            m.MAX_TOTAL_SUBSCRIBERS = 16384
        # Hotspot subnet overlap (private and public side).
        with self.assertRaises(m.L2Error):
            m.cgnat_add(["a", "10.10.10.0/25",
                         "203.0.113.1-203.0.113.1", "in0", "out0",
                         "256", "1024-65535"])
        with self.assertRaises(m.L2Error):
            m.cgnat_add(["a", "100.64.0.0/29",
                         "10.10.10.5-10.10.10.6", "in0", "out0",
                         "256", "1024-65535"])
        # BRAS pool overlap via bras.conf beside netstate.
        bras = os.path.join(os.path.dirname(self.tmp.name.rstrip("/")),
                            "bras.conf")
        # STATE_DIR is the tmp dir itself; bras.conf is its sibling.
        with open(bras, "w") as f:
            f.write("pool 100.99.0.10 100.99.0.100\n")
        try:
            with self.assertRaises(m.L2Error):
                m.cgnat_add(["a", "100.99.0.8/29",
                             "203.0.113.1-203.0.113.1", "in0", "out0",
                             "256", "1024-65535"])
        finally:
            os.unlink(bras)
        # snat target inside public pool.
        m.write_lines("firewall.rules",
                      ["snat 192.168.9.0/24 203.0.113.1 out0"])
        with self.assertRaises(m.L2Error):
            m.cgnat_add(["a", "100.64.0.0/29",
                         "203.0.113.1-203.0.113.2", "in0", "out0",
                         "256", "1024-65535"])

    def test_cgnat_lookup_invalid_port_clean(self):
        env = dict(os.environ, TITIAN_STATE_DIR=self.tmp.name,
                   TITIAN_SKIP_APPLY="1", TITIAN_SKIP_IFACE_CHECK="1")
        helper = os.path.join(REPO, "sbin", "titian-layer2.py")
        for args in (["cgnat", "lookup", "203.0.113.1", "abc"],
                     ["cgnat", "lookup", "203.0.113.1", "70000"],
                     ["cgnat", "lookup", "999.0.0.1", "80"],
                     ["cgnat", "json", "lookup", "203.0.113.1", "x"],
                     ["cgnat", "json", "lookup", "203.0.113.1", "-1"]):
            r = subprocess.run([sys.executable, helper] + args,
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 33, args)
            self.assertNotIn("Traceback", r.stderr)

    def test_nft_auth_set_timeout_and_gated_accept(self):
        m = self.m
        sess = m.hotspot_login("budi", "rahasia", "", "10.10.10.50",
                               "aa:bb:cc:dd:ee:01")
        sets = m.render_nft("sets")
        elem = [ln for ln in sets if "add element" in ln]
        self.assertEqual(len(elem), 1)
        # Idle deadline (600s) is sooner than session (3600s).
        self.assertRegex(elem[0], r"timeout (59\d|600)s")
        fwd = m.render_nft("forward")
        self.assertTrue(any("@hotspot_auth accept" in ln
                            and "ether saddr" in ln for ln in fwd))
        self.assertTrue(any("@hotspot_auth accept" in ln
                            and "ether daddr" in ln for ln in fwd))
        # No unconditional per-session accept for MAC-bound session.
        self.assertFalse(any("ip saddr 10.10.10.50 " in ln
                             and ln.rstrip().endswith(
                                 'comment "hotspot-%s"' % sess["id"])
                             for ln in fwd))

    def test_radius_retransmit_same_packet(self):
        m = self.m
        secret = "s3cret"
        sent = []

        class FakeSock(object):
            def __init__(self, *a):
                pass

            def settimeout(self, t):
                pass

            def connect(self, addr):
                pass

            def getsockname(self):
                return ("192.0.2.1", 0)

            def sendto(self, packet, addr):
                sent.append(packet)

            def recvfrom(self, n):
                if len(sent) < 3:
                    raise m.socket.timeout()
                data = sent[-1]
                ident = data[1]
                req_auth = data[4:20]
                header = struct.pack(">BBH", 2, ident, 20)
                resp = hashlib.md5(header + req_auth
                                   + secret.encode()).digest()
                return header + resp, ("192.0.2.53", 1812)

            def close(self):
                pass
        real = m.socket.socket
        m.socket.socket = FakeSock
        try:
            ok, _ = m.radius_auth("192.0.2.53", 1812, secret, "u", "p",
                                  "10.10.10.70", "aa:bb:cc:dd:ee:05",
                                  timeout=0.01)
        finally:
            m.socket.socket = real
        self.assertTrue(ok)
        self.assertEqual(len(sent), 3)
        self.assertEqual(sent[0], sent[1])
        self.assertEqual(sent[1], sent[2])


class PortalB3(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        load("titian_layer2_b3p", "sbin/titian-layer2.py", self.tmp.name)
        self.portal = load("titian_portal_b3",
                           "sbin/titian-hotspot-portal.py", self.tmp.name)
        m = self.portal.L2
        m.hotspot_add_profile(["umum", "10000", "5000", "3600", "600"])
        m.hotspot_set_server(["eth2", "10.10.10.0/24", "10.10.10.1",
                              "10.10.10.10-10.10.10.200", "1.1.1.1",
                              "eth1"])
        m.hotspot_add_user(["budi", "rahasia", "umum"])
        m.hotspot_enable([])

    def tearDown(self):
        self.tmp.cleanup()

    def test_client_mac_exact_ip(self):
        p = self.portal
        fbsd = ("? (10.10.10.50) at aa:bb:cc:dd:ee:50 on em0\n"
                "? (10.10.10.5) at aa:bb:cc:dd:ee:05 on em0\n")
        self.assertEqual(p._mac_from_neigh(fbsd, "10.10.10.5", False),
                         "aa:bb:cc:dd:ee:05")
        self.assertEqual(p._mac_from_neigh(fbsd, "10.10.10.9", False),
                         "")
        linux = ("10.10.10.50 dev eth2 lladdr aa:bb:cc:dd:ee:50 "
                 "REACHABLE\n"
                 "10.10.10.5 dev eth2 lladdr a:b:c:d:e:5 REACHABLE\n")
        self.assertEqual(p._mac_from_neigh(linux, "10.10.10.5", True),
                         "0a:0b:0c:0d:0e:05")

    def test_login_rate_limit(self):
        p = self.portal
        p._login_hits.clear()
        for _ in range(p.LOGIN_MAX):
            self.assertFalse(p.login_rate_limited("10.10.10.9"))
        self.assertTrue(p.login_rate_limited("10.10.10.9"))
        self.assertFalse(p.login_rate_limited("10.10.10.10"))

    def test_content_length_guarded(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0),
                                     self.portal.Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever,
                         daemon=True).start()
        try:
            for length, want in (("99999", 413), ("-5", 413),
                                 ("abc", 400)):
                conn = http.client.HTTPConnection("127.0.0.1", port,
                                                  timeout=5)
                conn.putrequest("POST", "/login")
                conn.putheader("Content-Length", length)
                conn.endheaders(b"x=1")
                resp = conn.getresponse()
                resp.read()
                conn.close()
                self.assertEqual(resp.status, want, length)
        finally:
            server.shutdown()


class FlowdB3(unittest.TestCase):
    def test_bpf_buffer_guards(self):
        with tempfile.TemporaryDirectory() as td:
            flow = load("titian_flowd_b3", "sbin/titian-flowd.py", td)

            def hdr(caplen, hdrlen):
                return (b"\x00" * 16
                        + struct.pack("IIH", caplen, caplen, hdrlen)
                        + b"\x00" * max(0, hdrlen - 26))
            frame = b"\x11" * 20
            good = hdr(len(frame), 26) + frame
            pad = ((26 + len(frame) + 3) & ~3) - (26 + len(frame))
            buf = good + b"\x00" * pad + good
            self.assertEqual(list(flow.parse_bpf_buffer(buf)),
                             [frame, frame])
            # hdrlen=0 / caplen=0 / truncated: no frames, no spin.
            self.assertEqual(list(flow.parse_bpf_buffer(hdr(20, 0))), [])
            self.assertEqual(list(flow.parse_bpf_buffer(hdr(0, 26))), [])
            self.assertEqual(
                list(flow.parse_bpf_buffer(hdr(9999, 26) + frame)), [])
            self.assertEqual(list(flow.parse_bpf_buffer(b"")), [])


class UnitsB3(unittest.TestCase):
    def test_units_no_restart_loop(self):
        for name in ("titian-dhcprelay", "titian-dhcpv6",
                     "titian-dns-cache"):
            txt = open(os.path.join(
                REPO, "install", "systemd", name + ".service")).read()
            self.assertIn("RestartPreventExitStatus=2", txt, name)
        txt = open(os.path.join(
            REPO, "install", "systemd",
            "titian-dns-cache.service")).read()
        self.assertIn(
            "ConditionPathExists=/etc/unbound/titian-dns-cache.conf",
            txt)

    def test_daemons_exit_zero_unconfigured(self):
        with tempfile.TemporaryDirectory() as td:
            env = dict(os.environ, TITIAN_STATE_DIR=td)
            for name in ("titian-dhcprelay.py", "titian-dhcpv6.py"):
                r = subprocess.run(
                    [sys.executable, os.path.join(REPO, "sbin", name)],
                    capture_output=True, text=True, env=env, timeout=10)
                self.assertEqual(r.returncode, 0, name + r.stderr)
                self.assertIn("no config", r.stderr)


class BrasShellB3(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        self.log = os.path.join(d, "fake.log")
        self.sessions = os.path.join(d, "sessions.txt")
        self.counter = os.path.join(d, "counter")
        with open(self.sessions, "w") as f:
            f.write("ifname | username | calling-sid | ip | type | "
                    "state | uptime | rx-bytes-raw | tx-bytes-raw\n")
            f.write("br-bras | aa:bb:cc:dd:ee:01 | aa:bb:cc:dd:ee:01 "
                    "| 10.99.45.10 | ipoe | active | 00:01:00 | "
                    "1000 | 2000\n")
            f.write("br-bras | aa:bb:cc:dd:ee:02 | aa:bb:cc:dd:ee:02 "
                    "| 10.99.45.11 | ipoe | active | 00:01:00 | "
                    "5000 | 6000\n")
        accel_cmd = os.path.join(d, "accel-cmd")
        with open(accel_cmd, "w") as f:
            f.write("#!/bin/sh\n"
                    "echo \"accel-cmd $*\" >> \"$FAKE_LOG\"\n"
                    "case \"$*\" in\n"
                    "  *\"show sessions\"*)\n"
                    "    n=$(cat \"$FAKE_COUNTER\" 2>/dev/null || echo 0)\n"
                    "    n=$((n+1)); echo $n > \"$FAKE_COUNTER\"\n"
                    "    if [ \"$n\" -ge 2 ]; then\n"
                    "      sed -e 's/| 1000 | 2000/| 2000 | 4000/' "
                    "-e 's/| 5000 | 6000/| 9000 | 6000/' "
                    "\"$FAKE_SESSIONS\"\n"
                    "    else cat \"$FAKE_SESSIONS\"; fi ;;\n"
                    "  *\"terminate ip\"*)\n"
                    "    ip=$(echo \"$*\" | awk '{print $NF}')\n"
                    "    grep -v \"| $ip |\" \"$FAKE_SESSIONS\" "
                    "> \"$FAKE_SESSIONS.tmp\" && "
                    "mv \"$FAKE_SESSIONS.tmp\" \"$FAKE_SESSIONS\" ;;\n"
                    "esac\n"
                    "exit 0\n")
        accel_bin = os.path.join(d, "accel-pppd")
        with open(accel_bin, "w") as f:
            f.write("#!/bin/sh\nsleep 30 >/dev/null 2>&1 &\n"
                    "echo $! > \"$BRAS_ACCEL_PID\"\n")
        nft = os.path.join(d, "nft")
        with open(nft, "w") as f:
            f.write("#!/bin/sh\necho \"nft $*\" >> \"$FAKE_LOG\"\nexit 0\n")
        for fn in (accel_cmd, accel_bin, nft):
            os.chmod(fn, 0o755)
        self.conf = os.path.join(d, "bras.conf")
        self.isolated = os.path.join(d, "isolated.conf")
        with open(self.conf, "w") as f:
            f.write("enable yes\ninterface eth0\n"
                    "radius-server 192.0.2.53\nradius-secret s3cret\n")
        with open(self.isolated, "w") as f:
            f.write("aa:bb:cc:dd:ee:01 10.99.45.10 br-bras tunggakan "
                    "2027-01-01 00:00:00 WIB\n"
                    "aa:bb:cc:dd:ee:02 10.99.45.11 br-bras tunggakan "
                    "2027-01-01 00:00:00 WIB\n")
        self.pidfile = os.path.join(d, "accel.pid")
        self.env = dict(
            os.environ, BRAS_CONF=self.conf,
            BRAS_ISOLATED=self.isolated,
            BRAS_ACCELCONF=os.path.join(d, "accel-ppp.conf"),
            BRAS_CHAPSECRETS=os.path.join(d, "chap-secrets"),
            BRAS_ACCEL_PID=self.pidfile, BRAS_ACCEL_BIN=accel_bin,
            BRAS_ACCEL_CMD=accel_cmd, BRAS_NFT=nft,
            BRAS_SYSCTL=os.path.join(d, "sysctl.conf"),
            FAKE_LOG=self.log, FAKE_SESSIONS=self.sessions,
            FAKE_COUNTER=self.counter)
        self.script = os.path.join(REPO, "sbin", "titian-bras.sh")
        self.sleeper = subprocess.Popen(["sleep", "30"])
        with open(self.pidfile, "w") as f:
            f.write(str(self.sleeper.pid))

    def tearDown(self):
        self.sleeper.kill()
        try:
            pid = int(open(self.pidfile).read())
            os.kill(pid, 9)
        except (OSError, ValueError):
            pass
        self.tmp.cleanup()

    def run_bras(self, *args):
        return subprocess.run(["sh", self.script] + list(args),
                              capture_output=True, text=True,
                              env=self.env, timeout=30)

    def test_ipoe_rate_keyed_by_ip_not_ifname(self):
        r = self.run_bras("show-sessions")
        self.assertEqual(r.returncode, 0, r.stderr)
        # ip .10: +1000 rx/+2000 tx in 1s -> 8000/16000 bps
        # ip .11: +4000 rx/+0 tx -> 32000/0 bps (shared ifname
        # keying would mix these up)
        self.assertIn("8000", r.stdout)
        self.assertIn("32000", r.stdout)

    def test_ipoe_disconnect_verify_and_isolir_cleanup(self):
        r = self.run_bras("disconnect", "10.99.45.10", "nonaktif")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("terminated", r.stdout)
        self.assertIn("stale isolir entry for 10.99.45.10 removed",
                      r.stdout)
        iso = open(self.isolated).read()
        self.assertNotIn("10.99.45.10", iso)
        self.assertIn("10.99.45.11", iso)

    def test_apply_reload_vs_restart_and_radius_options(self):
        r = self.run_bras("apply")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        pid1 = open(self.pidfile).read().strip()
        # Config-only change: radius timeout + backup server.
        r = self.run_bras("set-radius-timeout", "7")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("reloaded", r.stdout)
        self.assertEqual(open(self.pidfile).read().strip(), pid1)
        r = self.run_bras("set-radius-backup-server", "192.0.2.54")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(open(self.pidfile).read().strip(), pid1)
        conf = open(self.env["BRAS_ACCELCONF"]).read()
        self.assertIn("timeout=7", conf)
        self.assertIn("server=192.0.2.53,s3cret,auth-port=1812", conf)
        self.assertIn("server=192.0.2.54,s3cret,auth-port=1812", conf)
        self.assertIn("reload", open(self.log).read())
        # Structural change (interface) -> restart, new pid.
        txt = open(self.conf).read().replace("interface eth0",
                                             "interface eth9")
        with open(self.conf, "w") as f:
            f.write(txt)
        r = self.run_bras("apply")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("structural", r.stdout)
        self.assertNotEqual(open(self.pidfile).read().strip(), pid1)
        # Invalid timeout rejected.
        r = self.run_bras("set-radius-timeout", "99")
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
