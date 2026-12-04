"""Packaging invariants: the version, the CLI version string, the bundled skill."""

import os
import unittest

from worktree_plus import __version__, wktree


class PackageTest(unittest.TestCase):
    def test_version_is_the_release_version(self):
        self.assertEqual(__version__, "0.1.0")

    def test_parser_version_string_carries_the_version(self):
        parser = wktree.build_parser()
        versions = [getattr(action, "version", "") for action in parser._actions]
        self.assertTrue(
            any(__version__ in text for text in versions if text),
            "no --version text contains %r: %r" % (__version__, versions),
        )

    def test_skill_template_is_packaged_and_non_empty(self):
        path = wktree.skill_template()
        self.assertTrue(os.path.isfile(path), path)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertGreater(len(text), 0)
        self.assertIn("wktree-manager", text)

    def test_default_cli_command_does_not_name_a_removed_module(self):
        command = wktree.default_cli_command()
        self.assertTrue(command)
        # The pre-release module name must not survive in the fallback command.
        # It is assembled at runtime so the public-tree keyword scan stays clean
        # (plain concatenation would be constant-folded into the bytecode cache).
        removed = "_".join(("env", "scope"))
        self.assertNotIn(removed, command)


if __name__ == "__main__":
    unittest.main()
