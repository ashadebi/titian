#!/usr/bin/env python3
"""Layer 2 JSON API endpoint mock tests (helper = real, state = temp)."""
import importlib.util
import os
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Layer2Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["TITIAN_STATE_DIR"] = self.tmp.name
        os.environ["TITIAN_SBIN"] = os.path.join(REPO, "sbin")
        os.environ["TITIAN_SKIP_APPLY"] = "1"
        os.environ["TITIAN_SKIP_SERVICE"] = "1"
        os.environ["TITIAN_SKIP_IFACE_CHECK"] = "1"
        self.l2 = load("titian_layer2", os.path.join(
            REPO, "sbin", "titian-layer2.py"))
        self.api = load("titian_api", os.path.join(
            REPO, "sbin", "titian-api.py"))
        self.l2.cgnat_add(["utama", "100.64.0.0/29",
                           "203.0.113.1-203.0.113.2", "br-bras",
                           "enp9s0", "1024", "1024-65535"])

    def tearDown(self):
        self.tmp.cleanup()

    def test_cgnat_endpoints(self):
        st, data, _ = self.api.ep_cgnat(None)
        self.assertEqual(st, 200)
        self.assertEqual(data["profiles"][0]["name"], "utama")
        st, data, _ = self.api.ep_cgnat_profile(None, "utama")
        self.assertEqual(len(data["allocations"]), 6)
        st, data, _ = self.api.ep_cgnat_lookup(
            None, {"public": ["203.0.113.1"], "port": ["1500"]})
        self.assertEqual(data["allocation"]["private_ip"], "100.64.0.1")
        st, data, _ = self.api.ep_cgnat_export(
            None, {"profile": ["utama"]})
        self.assertIn("utama,100.64.0.1,203.0.113.1,1024,2047",
                      data["csv"])
        with self.assertRaises(self.api.ApiError):
            self.api.ep_cgnat_lookup(None, {"public": ["x"],
                                            "port": ["1"]})

    def test_snmp_and_hotspot_endpoints(self):
        os.environ["TITIAN_SNMPD_CONF"] = os.path.join(self.tmp.name,
                                                      "snmpd.conf")
        self.l2.snmp_add_community(["monitor", "198.51.100.0/24"])
        st, data, _ = self.api.ep_snmp(None)
        self.assertEqual(data["community_sources"], ["198.51.100.0/24"])
        self.assertNotIn("monitor", str(data))
        self.l2.hotspot_add_profile(["umum", "10000", "5000",
                                     "3600", "600"])
        self.l2.hotspot_set_server(["eth2", "10.10.10.0/24",
                                    "10.10.10.1",
                                    "10.10.10.10-10.10.10.200",
                                    "1.1.1.1", "eth1"])
        self.l2.hotspot_add_user(["budi", "rahasia", "umum"])
        self.l2.hotspot_enable([])
        self.l2.hotspot_login("budi", "rahasia", "", "10.10.10.50",
                              "aa:bb:cc:dd:ee:01")
        st, data, _ = self.api.ep_hotspot(None)
        self.assertTrue(data["enabled"])
        self.assertEqual(len(data["sessions"]), 1)
        self.assertNotIn("rahasia", str(data))
        st, data, _ = self.api.ep_hotspot_sessions(None)
        self.assertEqual(data["sessions"][0]["user"], "budi")
        st, data, _ = self.api.ep_hotspot_kick(
            None, "10.10.10.50", {"reason": "test"}, "tester")
        self.assertTrue(data["kicked"])


if __name__ == "__main__":
    unittest.main()
