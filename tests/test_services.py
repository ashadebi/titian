#!/usr/bin/env python3
"""Layer 2 remaining-services mock tests (no daemons needed)."""
import importlib.util
import os
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(state_dir):
    os.environ["TITIAN_STATE_DIR"] = state_dir
    os.environ["TITIAN_SKIP_SERVICE"] = "1"
    os.environ["TITIAN_SKIP_IFACE_CHECK"] = "1"
    spec = importlib.util.spec_from_file_location(
        "titian_services", os.path.join(REPO, "sbin",
                                        "titian-services.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Services(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = load(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_relay_dns_dhcpv6(self):
        m = self.m
        m.dispatch("dhcp-relay", ["server", "192.0.2.10", "eth1",
                                  "circuit1", "remote1"])
        m.dispatch("dhcp-relay", ["enable"])
        self.assertEqual(m.relay_cfg()["server"], "192.0.2.10")
        m.dispatch("dns-cache", ["listen", "10.0.0.1", "1.1.1.1",
                                 "64", "10.0.0.0/24"])
        m.dispatch("dns-cache", ["enable"])
        self.assertIn("forward-addr: 1.1.1.1",
                      m.dns_render(m.dns_cfg()))
        m.dispatch("dhcpv6", ["pool", "2001:db8:100::/48", "56",
                              "eth1", "2001:db8::53"])
        m.dispatch("dhcpv6", ["enable"])
        self.assertEqual(m.dhcpv6_cfg()["delegate"], 56)

    def test_firewall6_render(self):
        m = self.m
        m.dispatch("firewall6", ["filter", "forward", "permit", "tcp",
                                 "2001:db8::/32", "any", "eth1", "any"])
        m.dispatch("firewall6", ["filter", "forward", "deny", "all",
                                 "any", "any", "eth1", "any"])
        # Disabled: rules exist but nothing renders / has-state false.
        self.assertEqual(m.fw6_render_nft("forward"), [])
        self.assertEqual(m.main(["x", "has-state"]), 1)
        m.dispatch("firewall6", ["enable"])
        self.assertEqual(m.main(["x", "has-state"]), 0)
        nft = m.fw6_render_nft("forward")
        self.assertIn("ip6 saddr 2001:db8::/32", nft[0])
        self.assertTrue(nft[1].endswith("drop"))
        pf = m.fw6_render_pf()
        self.assertIn("inet6 proto tcp", pf[0])
        self.assertIn("block drop", pf[1])

    def test_wireguard_vrrp_flow_cloud(self):
        m = self.m
        pub = "A" * 43 + "="
        m.dispatch("wireguard", ["interface", "wg0",
                                 "10.99.0.1/24", "51820"])
        m.dispatch("wireguard", ["peer", "wg0", pub,
                                 "192.0.2.2:51820", "10.98.0.0/24",
                                 "25"])
        m.dispatch("wireguard", ["enable"])
        st = m.status_data("wireguard")
        self.assertEqual(st["interfaces"][0]["peers"][0]["keepalive"],
                         25)
        # Private key never in status/config output.
        self.assertNotIn("private", str(st).lower().replace(
            "private_key", ""))
        m.dispatch("vrrp", ["group", "10", "eth1",
                            "192.0.2.100/24", "150"])
        m.dispatch("vrrp", ["enable"])
        self.assertIn("virtual_router_id 10",
                      m.vrrp_render(m.vrrp_cfg()))
        m.dispatch("flow", ["exporter", "192.0.2.50", "2055",
                            "ipfix", "eth1", "1"])
        m.dispatch("flow", ["enable"])
        self.assertEqual(m.flow_cfg()["version"], "ipfix")
        m.dispatch("cloud", ["hostname", "titian1",
                             "192.0.2.10/24", "192.0.2.1",
                             "192.0.2.53"])
        m.dispatch("cloud", ["enable"])
        seed = os.path.join(self.tmp.name, "cloud-seed")
        self.assertTrue(os.path.isfile(os.path.join(seed,
                                                    "user-data")))
        self.assertIn("titian1",
                      open(os.path.join(seed, "meta-data")).read())

    def test_option82_and_dhcpv6_alloc(self):
        # Relay Option 82 insertion (daemon module helpers).
        spec = importlib.util.spec_from_file_location(
            "titian_dhcprelay",
            os.path.join(REPO, "sbin", "titian-dhcprelay.py"))
        relay = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(relay)
        pkt = bytes(240) + bytes([53, 1, 1, 255])
        out = relay.add_option82(pkt, "circ", "rem")
        self.assertIn(b"circ", out)
        self.assertIn(bytes([82]), out)
        # DHCPv6 allocation determinism per DUID.
        spec = importlib.util.spec_from_file_location(
            "titian_dhcpv6",
            os.path.join(REPO, "sbin", "titian-dhcpv6.py"))
        d6 = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(d6)
        cfg = {"pool": "2001:db8:100::/48", "delegate": 56,
               "interface": "eth1", "dns": "2001:db8::53"}
        p1, _ = d6.allocate(cfg, "aa", "fe80::1")
        p2, _ = d6.allocate(cfg, "aa", "fe80::1")
        p3, _ = d6.allocate(cfg, "bb", "fe80::2")
        self.assertEqual(str(p1), "2001:db8:100::/56")
        self.assertEqual(p1, p2)
        self.assertNotEqual(p1, p3)


if __name__ == "__main__":
    unittest.main()
