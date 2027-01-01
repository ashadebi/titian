#!/usr/bin/env python3
"""Layer 2 SNMP config-generation mock tests (no snmpd needed)."""
import importlib.util
import os
import stat
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_helper(state_dir, conf_path):
    os.environ["TITIAN_STATE_DIR"] = state_dir
    os.environ["TITIAN_SNMPD_CONF"] = conf_path
    os.environ["TITIAN_SKIP_SERVICE"] = "1"
    spec = importlib.util.spec_from_file_location(
        "titian_layer2", os.path.join(REPO, "sbin", "titian-layer2.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class SnmpConfig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conf = os.path.join(self.tmp.name, "snmpd.conf")
        self.m = load_helper(self.tmp.name, self.conf)

    def tearDown(self):
        self.tmp.cleanup()

    def test_enable_requires_community(self):
        with self.assertRaises(self.m.L2Error):
            self.m.snmp_enable([])
        # Rolled back: not left enabled without a community.
        self.assertFalse(self.m.snmp_state()["enabled"])

    def test_render_and_apply(self):
        m = self.m
        m.snmp_add_community(["monitor", "198.51.100.0/24"])
        m.snmp_set_listen(["192.0.2.10", "161"])
        m.snmp_set_token("location", ["Surabaya-DC1"])
        m.snmp_set_token("contact", ["noc@example.net"])
        m.snmp_enable([])
        text = open(self.conf).read()
        self.assertIn("agentaddress udp:192.0.2.10:161", text)
        self.assertIn("rocommunity monitor 198.51.100.0/24", text)
        self.assertIn("sysLocation Surabaya-DC1", text)
        self.assertIn("sysContact noc@example.net", text)
        self.assertIn("includeAllDisks", text)
        # Config holds a credential: mode 600.
        self.assertEqual(stat.S_IMODE(os.stat(self.conf).st_mode), 0o600)
        # API data must not leak the community value.
        d = m.snmp_status_data()
        self.assertEqual(d["community_sources"], ["198.51.100.0/24"])
        self.assertNotIn("monitor", str(d))
        # Duplicate community with other source rejected.
        with self.assertRaises(m.L2Error):
            m.snmp_add_community(["monitor", "203.0.113.0/24"])
        m.snmp_disable([])
        self.assertFalse(m.snmp_state()["enabled"])
        # Config kept after disable; communities kept for re-enable.
        self.assertEqual(len(m.snmp_state()["communities"]), 1)

    def test_default_listen_loopback(self):
        m = self.m
        m.snmp_add_community(["local", "127.0.0.0/8"])
        m.snmp_enable([])
        self.assertIn("agentaddress udp:127.0.0.1:161",
                      open(self.conf).read())


if __name__ == "__main__":
    unittest.main()
