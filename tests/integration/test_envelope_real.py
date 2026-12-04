"""Real-host integration for the envelope.

Skipped by default: it starts a real `dsh web` on a port in 18400–18599 and
needs ~5 s. Run it with:

    WKTREE_INTEGRATION=1 PYTHONPATH=src python3 -m unittest tests.integration.test_envelope_real -v

The unit tests use a fake probe result; this one is the only automated check
that the real path (prepare → boot → /proc → stop → evidence) still works.
"""

import os
import shutil
import subprocess
import tempfile
import unittest

from worktree_plus import envelope

ENABLED = os.environ.get("WKTREE_INTEGRATION") == "1"
HAVE_DSH = shutil.which("dsh") is not None


@unittest.skipUnless(ENABLED and HAVE_DSH, "set WKTREE_INTEGRATION=1 and have dsh on PATH")
class RealEnvelopeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="wktree-int-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(self.repo)
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "wktree int")
        with open(os.path.join(self.repo, "a.txt"), "w") as fh:
            fh.write("one\n")
        self.git("add", "a.txt")
        self.git("commit", "-q", "-m", "first")
        self._state = tempfile.mkdtemp(prefix="wktree-int-state-")
        self.addCleanup(shutil.rmtree, self._state, True)
        self._old = os.environ.get("XDG_STATE_HOME")
        os.environ["XDG_STATE_HOME"] = self._state

    def tearDown(self):
        if self._old is None:
            os.environ.pop("XDG_STATE_HOME", None)
        else:
            os.environ["XDG_STATE_HOME"] = self._old

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True)

    def test_plus_boots_reads_proc_and_stops(self):
        report = envelope.plus(worktree=self.repo)
        self.assertTrue(report["ok"], [r for r in report["rows"] if r["status"] == "fail"])
        rows = {row["axis"]: row for row in report["rows"]}
        self.assertEqual(rows["dsh-home"]["status"], "pass")
        self.assertEqual(rows["agents"]["status"], "pass")
        self.assertEqual(rows["mcp"]["status"], "pass")
        self.assertEqual(rows["sandbox"]["status"], "pass")
        self.assertEqual(rows["boot"]["status"], "pass")
        self.assertEqual(rows["config-surface"]["status"], "pass")
        self.assertTrue(report["probe"]["stopped"])
        self.assertIsNotNone(report["probe"]["boot_seconds"])
        self.assertEqual(report["contract"]["schema"], envelope.SCHEMA_PLUS)

        # the throwaway host is gone and its port is free
        port = report["probe"]["port"]
        self.assertFalse(envelope._port_open(port))
        state = report["state_dir"]
        self.assertTrue(os.path.isfile(os.path.join(state, "evidence.json")))

        result = envelope.minus(self.repo)
        self.assertTrue(result["removed"])
        self.assertFalse(os.path.exists(state))


if __name__ == "__main__":
    unittest.main()
