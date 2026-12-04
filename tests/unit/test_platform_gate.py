"""plus/minus need Linux and a mounted /proc; create/list/remove must still work.

The gate is deliberately loud: off Linux (or with /proc missing) `plus` and
`minus` exit 69 and say why, rather than silently doing nothing or half
removing state. The plain git verbs never call the gate.
"""

import contextlib
import io
import json
import os
import sys
import unittest
import unittest.mock

from worktree_plus import wktree

from tests.unit.test_wktree import WktreeRepoCase


class PlatformGateTest(WktreeRepoCase):
    def _run(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = wktree.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_plus_is_refused_off_linux(self):
        with unittest.mock.patch.object(sys, "platform", "darwin"):
            code, _out, err = self._run(["plus"])
        self.assertEqual(code, wktree.EXIT_ENV)
        self.assertIn("Linux", err)

    def test_minus_is_refused_off_linux(self):
        with unittest.mock.patch.object(sys, "platform", "darwin"):
            code, _out, err = self._run(["minus"])
        self.assertEqual(code, wktree.EXIT_ENV)
        self.assertIn("Linux", err)

    def test_plus_is_refused_without_a_mounted_proc(self):
        real_isfile = os.path.isfile

        def fake_isfile(path):
            if path == "/proc/self/stat":
                return False
            return real_isfile(path)

        with unittest.mock.patch.object(
            wktree.os.path, "isfile", side_effect=fake_isfile
        ):
            code, _out, err = self._run(["plus"])
        self.assertEqual(code, wktree.EXIT_ENV)
        self.assertIn("/proc", err)

    def test_create_still_works_off_linux(self):
        with unittest.mock.patch.object(sys, "platform", "darwin"):
            code, out, _err = self._run(
                ["create", "--cwd", self.repo, "--json", "mac-ok"]
            )
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["created"])
        self.assertTrue(os.path.isdir(payload["path"]))

    def test_list_still_works_off_linux(self):
        with unittest.mock.patch.object(sys, "platform", "darwin"):
            code, out, _err = self._run(["list", "--cwd", self.repo, "--json"])
        self.assertEqual(code, 0)
        listed = json.loads(out)["worktrees"]
        self.assertTrue(listed[0]["main"])


if __name__ == "__main__":
    unittest.main()
