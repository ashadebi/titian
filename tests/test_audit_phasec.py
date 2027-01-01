#!/usr/bin/env python3
"""Phase C live-lab regression tests (2027-01-01).

Bugs proven live on lab guests, fixed in this stack:
- nft hotspot_auth elements survive kick/expiry (flush table does
  not clear sets) -> render must flush the set.
- pf persist tables merge on anchor reload -> fw.sh flushes tables.
- pf idle counters: table has no bytes; parse anchor rule counters.
- dhcpv6 configured for a missing interface -> clean exit 2.
- dns-cache listen address not assigned -> check exit 2.
- API missing backend script -> BackendUnavailable (200
  available:false), never 500, on either OS.
"""
import importlib.util
import os
import subprocess
import tempfile
import unittest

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


class NftFlushSet(unittest.TestCase):
    def test_render_sets_flushes_auth_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = load("titian_layer2_c", "sbin/titian-layer2.py", tmp)
            m.hotspot_add_profile(["umum", "5000", "5000", "3600", "600"])
            m.hotspot_set_server(["eth2", "10.10.10.0/24", "10.10.10.1",
                                  "10.10.10.10-10.10.10.100", "1.1.1.1",
                                  "eth1"])
            m.hotspot_enable([])
            lines = m.render_nft("sets")
            self.assertIn("flush set inet titian hotspot_auth", lines)
            add = [i for i, ln in enumerate(lines)
                   if ln.startswith("add set")][0]
            flush = lines.index("flush set inet titian hotspot_auth")
            self.assertLess(add, flush)


class PfCounters(unittest.TestCase):
    def test_parse_anchor_rule_counters(self):
        with tempfile.TemporaryDirectory() as tmp:
            portal = load("titian_portal_c",
                          "sbin/titian-hotspot-portal.py", tmp)
            portal.L2.IS_LINUX = False
            sample = (
                "pass in quick on epair0a inet from 10.10.20.89 to any "
                "flags S/SA keep state dnpipe 41000\n"
                "  [ Evaluations: 1 Packets: 3 Bytes: 252 States: 1 ]\n"
                "pass out quick on epair0a inet from any to 10.10.20.89 "
                "flags S/SA keep state dnpipe 41001\n"
                "  [ Evaluations: 1 Packets: 3 Bytes: 252 States: 1 ]\n"
                "block drop in quick on epair0a inet from 10.10.20.0/24 "
                "to any\n"
                "  [ Evaluations: 9 Packets: 9 Bytes: 999 States: 0 ]\n")
            orig = portal.subprocess.run
            portal.subprocess.run = lambda *a, **k: subprocess.CompletedProcess(
                a, 0, stdout=sample, stderr="")
            try:
                self.assertEqual(portal.pf_counter_bytes(),
                                 {"10.10.20.89": 504})
            finally:
                portal.subprocess.run = orig


class Dhcpv6MissingIface(unittest.TestCase):
    def test_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = load("titian_dhcpv6_c", "sbin/titian-dhcpv6.py", tmp)
            m.S.dhcpv6_cfg = lambda: {
                "pool": "2001:db8:100::/48", "delegate": 56,
                "interface": "no-such-iface-xyz", "dns": "2001:db8::53"}
            self.assertEqual(m.main(), 2)


class DnsCacheCheck(unittest.TestCase):
    def test_unassigned_listen_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = load("titian_services_c", "sbin/titian-services.py", tmp)
            m.dns_cfg = lambda: {"listen": "192.0.2.222",
                                 "upstream": "1.1.1.1", "cache": 64,
                                 "allow": "10.0.0.0/24"}
            self.assertEqual(m.dns_cache_check(), 2)
            m.dns_cfg = lambda: {"listen": "127.0.0.1",
                                 "upstream": "1.1.1.1", "cache": 64,
                                 "allow": "10.0.0.0/24"}
            self.assertEqual(m.dns_cache_check(), 0)


class ApiBackendUnavailable(unittest.TestCase):
    def test_missing_backend_both_os(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = load("titian_api_c", "sbin/titian-api.py", tmp)
            for is_linux in (True, False):
                m.IS_LINUX = is_linux
                with self.assertRaises(m.BackendUnavailable):
                    m.run_backend(["/nonexistent/titian-pppoe.sh", "show"])


class FwPfFlush(unittest.TestCase):
    def test_pf_apply_flushes_tables(self):
        src = open(os.path.join(REPO, "sbin/titian-fw.sh")).read()
        self.assertIn("pfctl -a titian -F Tables", src)


if __name__ == "__main__":
    unittest.main()


class UpdateGuardTest(unittest.TestCase):
    def test_package_must_contain_updater(self):
        src = open(os.path.join(REPO, "sbin", "titian-update.sh")).read()
        self.assertIn("pkg_has_updater", src)
        self.assertIn("does not contain titian-update.sh", src)
