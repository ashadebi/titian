#!/usr/bin/env python3
"""Regression tests for the 2027-01-01 audit fixes (findings 1-11)."""
import importlib.util
import os
import stat
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(name, rel, env=None):
    if env:
        os.environ.update(env)
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(REPO, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ServicesFw6(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = load("svc_audit", "sbin/titian-services.py",
                      {"TITIAN_STATE_DIR": self.tmp.name,
                       "TITIAN_SKIP_SERVICE": "1",
                       "TITIAN_SKIP_IFACE_CHECK": "1"})

    def tearDown(self):
        self.tmp.cleanup()

    def test_injection_iface_rejected(self):
        m = self.m
        for bad in ('bad";drop', "../etc", "-a", "a b", "eth1;reboot",
                    "x" * 40):
            with self.assertRaises(m.SError):
                m.dispatch("firewall6", ["filter", "forward", "permit",
                                         "tcp", "any", "any", bad,
                                         "any"])
        self.assertEqual(m.read_lines(), [])

    def test_direction_semantics(self):
        m = self.m
        with self.assertRaises(m.SError):  # input + out-iface
            m.dispatch("firewall6", ["filter", "input", "permit",
                                     "tcp", "any", "any", "any",
                                     "eth1"])
        with self.assertRaises(m.SError):  # output + in-iface
            m.dispatch("firewall6", ["filter", "output", "permit",
                                     "tcp", "any", "any", "eth1",
                                     "any"])

    def test_pf_unused_direction_loud(self):
        m = self.m
        m.IS_LINUX = False
        # forward + out-iface rejected at dispatch on FreeBSD
        with self.assertRaises(m.SError):
            m.dispatch("firewall6", ["filter", "forward", "permit",
                                     "tcp", "any", "any", "eth1",
                                     "eth2"])
        # and at render if state arrived from elsewhere
        m.write_lines(["firewall6 enable",
                       "firewall6 filter forward permit tcp any any "
                       "in eth1 out eth2"])
        with self.assertRaises(m.SError):
            m.fw6_render_pf()

    def test_corrupt_state_line_rejected(self):
        m = self.m
        m.write_lines(["firewall6 enable",
                       'firewall6 filter forward permit tcp any any '
                       'in bad";drop out any'])
        with self.assertRaises(m.SError):
            m.fw6_render_nft("forward")

    def test_disable_removes_render(self):
        m = self.m
        m.dispatch("firewall6", ["filter", "forward", "permit", "tcp",
                                 "any", "any", "eth1", "any"])
        m.dispatch("firewall6", ["enable"])
        self.assertTrue(m.fw6_render_nft("forward"))
        self.assertEqual(m.main(["x", "has-state"]), 0)
        m.dispatch("firewall6", ["disable"])
        self.assertEqual(m.fw6_render_nft("forward"), [])
        self.assertEqual(m.fw6_render_pf(), [])
        self.assertEqual(m.main(["x", "has-state"]), 1)
        self.assertTrue(m.fw6_rules())  # config kept

    def test_secret_file_mode(self):
        m = self.m
        m.write_lines(["wireguard wg0 private-key X"],
                      "services-secrets.conf", mode=0o600)
        p = os.path.join(self.tmp.name, "services-secrets.conf")
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
        self.assertEqual([f for f in os.listdir(self.tmp.name)
                          if "tmp" in f], [])


class ApiRedactScope(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = load("api_audit", "sbin/titian-api.py")

    def test_community_redacted(self):
        api = self.api
        txt = ("community LABCOMM1 source 10.0.0.0/8\n"
               "rocommunity LABCOMM1 10.0.0.0/8\n"
               "snmp-server community LABCOMM1 RO\n"
               "private-key ABCDEF\n"
               "hostname r1")
        out, n = api.redact_secret_lines(txt)
        self.assertNotIn("LABCOMM1", out)
        self.assertNotIn("ABCDEF", out)
        self.assertIn("hostname r1", out)
        self.assertEqual(n, 4)
        self.assertNotIn("LABCOMM1", api._redact_text(txt))
        self.assertNotIn("LABCOMM1",
                         api.sanitize_backend_text(
                             "community LABCOMM1 source x"))

    def test_token_scope_parse(self):
        api = self.api
        with tempfile.TemporaryDirectory() as d:
            cfgp = os.path.join(d, "api.conf")
            with open(cfgp, "w") as f:
                f.write("bind 127.0.0.1\nport 8443\n")
                f.write("token ro %s read\n" % ("a" * 64))
                f.write("token full %s\n" % ("b" * 64))
            cfg = api.Config(cfgp)
            cfg.load()
            self.assertEqual(cfg.token_scope("ro"), "read")
            self.assertEqual(cfg.token_scope("full"), "full")
            self.assertEqual(stat.S_IMODE(os.stat(cfgp).st_mode) & 0o777,
                             stat.S_IMODE(os.stat(cfgp).st_mode))

    def test_gentoken_file_mode_and_scope(self):
        api = self.api
        with tempfile.TemporaryDirectory() as d:
            cfgp = os.path.join(d, "api.conf")
            with open(cfgp, "w") as f:
                f.write("bind 127.0.0.1\n")

            class A:
                name = "ro1"
                config = cfgp
                scope = "read"
            import contextlib, io
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(api.cmd_gentoken(A()), 0)
            self.assertEqual(stat.S_IMODE(os.stat(cfgp).st_mode), 0o600)
            self.assertIn(" read", open(cfgp).read())
            self.assertEqual([f for f in os.listdir(d) if "tmp" in f],
                             [])

    def test_handler_hardening_attrs(self):
        api = self.api
        self.assertEqual(api.Handler.timeout, 30)
        self.assertEqual(api.ApiServer.request_queue_size, 64)
        self.assertTrue(api._bucket_hit({}, "x", 0) is False)
        b = {}
        self.assertFalse(api._bucket_hit(b, "x", 2))
        self.assertFalse(api._bucket_hit(b, "x", 2))
        self.assertTrue(api._bucket_hit(b, "x", 2))


class WebUrlForm(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = load("web_audit", "web/titian-web.py")

    def test_http_rejected_without_lab_flag(self):
        web = self.web
        with self.assertRaises(web.ApiError):
            web.validate_api_url("http://192.0.2.1:8443", 0)
        self.assertEqual(
            web.validate_api_url("http://192.0.2.1:8443", 1),
            ("http", "192.0.2.1", 8443))
        self.assertEqual(
            web.validate_api_url("https://192.0.2.1:8443", 0),
            ("https", "192.0.2.1", 8443))
        with self.assertRaises(web.ApiError):
            web.validate_api_url("https://192.0.2.1:notaport", 0)
        with self.assertRaises(web.ApiError):
            web.validate_api_url("ftp://192.0.2.1", 1)

    def test_token_file_mode(self):
        web = self.web
        with tempfile.TemporaryDirectory() as d:
            old = (web.DATA_DIR, web.TOKEN_FILE)
            web.DATA_DIR = d
            web.TOKEN_FILE = os.path.join(d, "nas-tokens.conf")
            try:
                web.set_token("nas1", "a" * 64)
                self.assertEqual(
                    stat.S_IMODE(os.stat(web.TOKEN_FILE).st_mode), 0o600)
                self.assertEqual([f for f in os.listdir(d)
                                  if "tmp" in f], [])
            finally:
                web.DATA_DIR, web.TOKEN_FILE = old


class FwShellFuncs(unittest.TestCase):
    def run_funcs(self, script):
        fw = open(os.path.join(REPO, "sbin/titian-fw.sh")).read()
        funcs = fw[fw.index("valid_v4()"):fw.index("default_iface()")]
        out = subprocess.run(["sh", "-c", funcs + "\nOS=Linux\n" + script],
                             capture_output=True, text=True)
        return out.stdout

    def test_valid_v4_overflow(self):
        out = self.run_funcs(
            "valid_v4 99999999999999999999999999.1.1.1; echo huge=$?\n"
            "valid_v4 256.1.1.1; echo over=$?\n"
            "valid_v4 010.1.1.1; echo leadzero=$?\n"
            "valid_v4 10.1.1.1; echo ok=$?\n"
            "valid_port 99999999999999999999; echo port=$?\n"
            "valid_cidr 10.0.0.0/999999999999; echo cidr=$?\n")
        self.assertIn("huge=1", out)
        self.assertIn("over=1", out)
        self.assertIn("leadzero=1", out)
        self.assertIn("ok=0", out)
        self.assertIn("port=1", out)
        self.assertIn("cidr=1", out)

    def test_iface_exists_traversal(self):
        out = self.run_funcs(
            "iface_exists ../net; echo trav=$?\n"
            "iface_exists ../../etc; echo trav2=$?\n"
            "iface_exists -a; echo dash=$?\n"
            "iface_exists 'eth0;id'; echo semi=$?\n"
            "iface_exists lo; echo lo=$?\n")
        self.assertIn("trav=1", out)
        self.assertIn("trav2=1", out)
        self.assertIn("dash=1", out)
        self.assertIn("semi=1", out)
        if os.path.isdir("/sys/class/net/lo"):
            self.assertIn("lo=0", out)

    def test_pf_validate_before_install(self):
        fw = open(os.path.join(REPO, "sbin/titian-fw.sh")).read()
        pf = fw[fw.index("pf_apply()"):]
        self.assertLess(pf.index('pfctl -a titian -n -f "$tmp"'),
                        pf.index('cp -f "$tmp" "$PF_ANCHOR_FILE"'))
        self.assertIn("SKIPPED (iface $4 missing)", pf)
        self.assertIn("SKIPPED (iface $3 missing)", pf)

    def test_nd_tightened(self):
        fw = open(os.path.join(REPO, "sbin/titian-fw.sh")).read()
        self.assertNotIn("forward icmpv6 type { nd-", fw)
        self.assertIn("input ip6 saddr fe80::/10 ip6 hoplimit 255 icmpv6", fw)
        self.assertIn("ip6 hoplimit 255", fw)
        self.assertNotIn("from any to any icmp6-type", fw)


if __name__ == "__main__":
    unittest.main()
