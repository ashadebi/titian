#!/usr/bin/env python3
"""Phase D follow-up regressions (no root, no live daemon)."""
import importlib.util
import os
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_layer2(state_dir):
    os.environ["TITIAN_STATE_DIR"] = state_dir
    os.environ["TITIAN_SKIP_APPLY"] = "1"
    os.environ["TITIAN_SKIP_SERVICE"] = "1"
    os.environ.pop("TITIAN_SKIP_IFACE_CHECK", None)
    spec = importlib.util.spec_from_file_location(
        "titian_layer2_d", os.path.join(REPO, "sbin",
                                        "titian-layer2.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class BrasRender(unittest.TestCase):
    def render(self, conf_text):
        tmp = tempfile.mkdtemp()
        conf = os.path.join(tmp, "bras.conf")
        accel = os.path.join(tmp, "accel-ppp.conf")
        with open(conf, "w") as f:
            f.write(conf_text)
        env = dict(os.environ, BRAS_CONF=conf, BRAS_ACCELCONF=accel,
                   BRAS_CHAPSECRETS=os.path.join(tmp, "chap-secrets"),
                   BRAS_ISOLATED=os.path.join(tmp, "isolated.conf"))
        r = subprocess.run(["sh", os.path.join(REPO, "sbin",
                                               "titian-bras.sh"),
                            "generate"], env=env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(accel) as f:
            return f.read()

    def test_ipoe_shared_and_pool_range_form(self):
        out = self.render(
            "enable yes\ninterface eth1\npool 10.99.44.10 10.99.44.100\n"
            "ipoe-enable yes\nipoe-pool 10.99.45.10 10.99.45.100\n"
            "ipoe-member eth2\n")
        # shared bridge: one session per client MAC, not per iface.
        self.assertIn("interface=br-bras,mode=L2,shared=1,"
                      "start=dhcpv4", out)
        # accel-ppp ippool range is x.x.x.x-y (last octet only);
        # a full-IP end parses as a 1-address pool.
        self.assertIn("10.99.44.10-100,name=pppoe-pool", out)
        self.assertIn("10.99.45.10-100,name=ipoe-pool", out)
        self.assertNotIn("10.99.45.10-10.99.45.100", out)

    def test_radius_blast_protection(self):
        out = self.render(
            "enable yes\ninterface eth1\npool 10.99.44.10 10.99.44.100\n"
            "radius-server 192.0.2.53\nradius-secret testsecret\n"
            "radius-backup-server 192.0.2.54\nradius-timeout 2\n")
        self.assertIn("blast-protection=1", out)
        self.assertIn("server=192.0.2.53,", out)
        self.assertIn("server=192.0.2.54,", out)
        self.assertIn("timeout=2", out)


class HotspotMissingIface(unittest.TestCase):
    def test_apply_loud_and_status_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = load_layer2(tmp)
            os.environ["TITIAN_SKIP_IFACE_CHECK"] = "1"
            try:
                m.hotspot_add_profile(["umum", "5000", "5000",
                                       "3600", "600"])
                m.hotspot_set_server(
                    ["nope0", "10.10.10.0/24", "10.10.10.1",
                     "10.10.10.10-10.10.10.100", "1.1.1.1", "eth1"])
            finally:
                os.environ.pop("TITIAN_SKIP_IFACE_CHECK", None)
            # enable line written directly: apply must refuse loudly.
            lines = m.read_lines("hotspot.conf")
            m.write_lines("hotspot.conf", lines + ["enable"])
            with self.assertRaises(m.L2Error) as cm:
                m.hotspot_apply()
            self.assertIn("nope0", str(cm.exception))
            self.assertIn("does not exist", str(cm.exception))
            d = m.hotspot_status_data()
            self.assertIn("nope0", d["warning"])


class InstallerRcD(unittest.TestCase):
    def test_freebsd_api_rcd_supervisor_pidfile(self):
        with open(os.path.join(REPO, "install",
                               "titian-install.sh")) as f:
            s = f.read()
        self.assertIn("/usr/local/etc/rc.d/titian-api", s)
        # -P supervisor pid + pinned procname: rc.subr status works.
        self.assertIn("-P /var/run/titian-api.pid", s)
        self.assertIn('procname="/usr/sbin/daemon"', s)
        self.assertNotIn("-p /var/run/titian-api.pid", s)


if __name__ == "__main__":
    unittest.main()
