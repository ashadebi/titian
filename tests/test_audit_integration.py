#!/usr/bin/env python3
"""Integration regression: merged _atomic_write keeps both audit
properties -- O_EXCL temp at final 0600 mode before content is
written, and callable writer + fsync + atomic rename."""
import importlib.util
import os
import stat
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_layer2(state_dir):
    os.environ["TITIAN_STATE_DIR"] = state_dir
    os.environ["TITIAN_SKIP_APPLY"] = "1"
    os.environ["TITIAN_SKIP_SERVICE"] = "1"
    spec = importlib.util.spec_from_file_location(
        "titian_layer2_integration",
        os.path.join(REPO, "sbin/titian-layer2.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class AtomicWriteMerge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = load_layer2(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _check(self, name, data, expect):
        path = os.path.join(self.tmp.name, name)
        self.m._atomic_write(path, data)
        with open(path) as f:
            self.assertEqual(f.read(), expect)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        leftovers = [n for n in os.listdir(self.tmp.name)
                     if ".tmp-" in n]
        self.assertEqual(leftovers, [])

    def test_text_and_callable_both_0600(self):
        self._check("a.conf", "text\n", "text\n")
        self._check("b.conf", lambda f: f.write("callable\n"),
                    "callable\n")
        # mode=None must not widen permissions
        path = os.path.join(self.tmp.name, "c.conf")
        self.m._atomic_write(path, "x\n", mode=None)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
