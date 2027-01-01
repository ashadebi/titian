#!/usr/bin/env python3
"""Layer 2 CGNAT unit/mock tests (no root, no live firewall).

Run: python3 -m unittest tests.test_layer2_cgnat -v
  or python3 tests/test_layer2_cgnat.py
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HELPER = os.path.join(REPO, "sbin", "titian-layer2.py")


def load_helper(state_dir):
    os.environ["TITIAN_STATE_DIR"] = state_dir
    os.environ["TITIAN_SKIP_APPLY"] = "1"
    os.environ["TITIAN_SKIP_IFACE_CHECK"] = "1"
    spec = importlib.util.spec_from_file_location("titian_layer2", HELPER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class CgnatAllocation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = load_helper(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def profile(self, *a):
        return self.m.CgnatProfile(*a)

    def test_deterministic_allocation(self):
        p = self.profile("utama", "100.64.0.0/29",
                         "203.0.113.1-203.0.113.2", "br-bras", "enp9s0",
                         "1024", "1024-65535")
        # 6 usable subscribers, 63 blocks/public IP: all on first IP.
        a = p.allocations()
        self.assertEqual(len(a), 6)
        self.assertEqual(a[0]["private_ip"], "100.64.0.1")
        self.assertEqual((a[0]["public_ip"], a[0]["port_lo"],
                          a[0]["port_hi"]),
                         ("203.0.113.1", 1024, 2047))
        self.assertEqual((a[5]["private_ip"], a[5]["port_lo"]),
                         ("100.64.0.6", 1024 + 5 * 1024))
        # Pure function: rebuilding gives identical allocations.
        p2 = self.profile("utama", "100.64.0.0/29",
                          "203.0.113.1-203.0.113.2", "br-bras", "enp9s0",
                          "1024", "1024-65535")
        self.assertEqual(a, p2.allocations())

    def test_spill_to_second_public_ip(self):
        p = self.profile("kecil", "100.64.0.0/29",
                         "203.0.113.1-203.0.113.2", "in0", "out0",
                         "16384", "1024-65535")
        # floor(64512/16384)=3 blocks/IP; subscriber 4 lands on IP 2.
        self.assertEqual(p.blocks_per_pub, 3)
        a = p.allocations()
        self.assertEqual(a[3]["public_ip"], "203.0.113.2")
        self.assertEqual(a[3]["port_lo"], 1024)

    def test_lookup_and_tail_ports(self):
        p = self.profile("kecil", "100.64.0.0/29",
                         "203.0.113.1-203.0.113.2", "in0", "out0",
                         "16384", "1024-65535")
        hit = p.lookup("203.0.113.2", 2000)
        self.assertEqual(hit["private_ip"], "100.64.0.4")
        # Tail past last full block (1024+3*16384=50176..65535).
        self.assertIsNone(p.lookup("203.0.113.1", 60000))
        # Last subscriber owns block 2 on the second public IP.
        self.assertEqual(p.lookup("203.0.113.2", 40000)["private_ip"],
                         "100.64.0.6")
        self.assertIsNone(p.lookup("203.0.113.9", 2000))

    def test_auto_block(self):
        p = self.profile("auto1", "100.64.0.0/24",
                         "203.0.113.1-203.0.113.2", "in0", "out0",
                         "auto", "1024-65535")
        # 254 subs, 2 IPs: block 512 -> 126/IP = 252 (short);
        # block 256 -> 252/IP = 504 (fits). Auto must pick 256.
        self.assertEqual(p.block, 256)
        self.assertIn("block 256", p.canonical())

    def test_overflow_rejected(self):
        with self.assertRaises(self.m.L2Error) as cm:
            self.profile("penuh", "100.64.0.0/24",
                         "203.0.113.1-203.0.113.1", "in0", "out0",
                         "4096", "1024-65535")
        self.assertIn("overflow", str(cm.exception))
        with self.assertRaises(self.m.L2Error):
            self.profile("penuh2", "100.64.0.0/16",
                         "203.0.113.1-203.0.113.1", "in0", "out0",
                         "auto", "1024-65535")

    def test_add_del_overlap_and_csv(self):
        m = self.m
        m.cgnat_add(["utama", "100.64.0.0/29", "203.0.113.1-203.0.113.2",
                     "br-bras", "enp9s0", "auto", "1024-65535"])
        # Replay-safe duplicate.
        m.cgnat_add(["utama", "100.64.0.0/29", "203.0.113.1-203.0.113.2",
                     "br-bras", "enp9s0", "auto", "1024-65535"])
        self.assertEqual(len(m.cgnat_profiles()), 1)
        # Overlapping private pool rejected.
        with self.assertRaises(m.L2Error):
            m.cgnat_add(["lain", "100.64.0.0/30", "203.0.113.5-203.0.113.6",
                         "br-bras", "enp9s0", "256", "1024-65535"])
        # Overlapping public pool rejected.
        with self.assertRaises(m.L2Error):
            m.cgnat_add(["lain", "100.64.1.0/29", "203.0.113.2-203.0.113.3",
                         "br-bras", "enp9s0", "256", "1024-65535"])
        # Plain snat overlapping the subscriber pool rejected.
        m.write_lines("firewall.rules",
                      ["snat 100.64.2.0/29 203.0.113.9 enp9s0"])
        with self.assertRaises(m.L2Error):
            m.cgnat_add(["lain", "100.64.2.0/29", "203.0.113.5-203.0.113.6",
                         "br-bras", "enp9s0", "256", "1024-65535"])
        m.write_lines("firewall.rules", [])
        # CSV export deterministic.
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            m.cgnat_export(["utama"])
        lines = buf.getvalue().strip().split("\n")
        self.assertEqual(lines[0],
                         "profile,private_ip,public_ip,port_lo,port_hi")
        self.assertEqual(len(lines), 7)
        self.assertTrue(lines[1].startswith("utama,100.64.0.1,203.0.113.1,"))
        # Delete with `auto` repeated resolves to the stored block.
        m.cgnat_del(["utama", "100.64.0.0/29", "203.0.113.1-203.0.113.2",
                     "br-bras", "enp9s0", "auto", "1024-65535"])
        self.assertEqual(m.cgnat_profiles(), [])

    def test_renderers(self):
        m = self.m
        m.cgnat_add(["utama", "100.64.0.0/30", "203.0.113.1-203.0.113.1",
                     "br-bras", "enp9s0", "1024", "1024-65535"])
        nft = m.render_nft("postrouting")
        self.assertTrue(any("snat ip to 203.0.113.1:1024-2047" in ln
                            for ln in nft))
        self.assertTrue(any("meta l4proto != { tcp, udp }" in ln
                            for ln in nft))
        fwd = m.render_nft("forward")
        self.assertEqual(len(fwd), 1)
        self.assertIn('iif "br-bras" oif "enp9s0"', fwd[0])
        pf = m.render_pf("nat")
        self.assertTrue(any("port 1024:2047" in ln for ln in pf))
        self.assertTrue(m.has_state())

    def test_cli_json_roundtrip(self):
        env = dict(os.environ, TITIAN_STATE_DIR=self.tmp.name,
                   TITIAN_SKIP_APPLY="1", TITIAN_SKIP_IFACE_CHECK="1")
        r = subprocess.run([sys.executable, HELPER, "cgnat", "add",
                            "utama", "100.64.0.0/29",
                            "203.0.113.1-203.0.113.2", "br-bras",
                            "enp9s0", "1024", "1024-65535"],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run([sys.executable, HELPER, "cgnat", "json",
                            "lookup", "203.0.113.1", "1500"],
                           capture_output=True, text=True, env=env)
        data = json.loads(r.stdout)
        self.assertEqual(data["allocation"]["private_ip"], "100.64.0.1")
        r = subprocess.run([sys.executable, HELPER, "cgnat", "add",
                            "penuh", "100.65.0.0/24",
                            "203.0.113.9-203.0.113.9", "br-bras",
                            "enp9s0", "4096", "1024-65535"],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 33)
        self.assertIn("overflow", r.stderr)


if __name__ == "__main__":
    unittest.main()
