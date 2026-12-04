"""`wktree create/remove/list` must be plain git, with no config writes."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import unittest.mock

from worktree_plus import wktree


class WktreeRepoCase(unittest.TestCase):
    """A throwaway repo + one commit, so worktree commands have something to act on."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="wktree-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(self.repo)
        self.git("init", "-q", cwd=self.repo)
        self.git("config", "user.email", "t@example.invalid", cwd=self.repo)
        self.git("config", "user.name", "wktree test", cwd=self.repo)
        with open(os.path.join(self.repo, "a.txt"), "w") as f:
            f.write("one\n")
        self.git("add", "a.txt", cwd=self.repo)
        self.git("commit", "-q", "-m", "first", cwd=self.repo)

    def git(self, *args, cwd=None):
        p = subprocess.run(
            ["git", *args],
            cwd=cwd or self.repo,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if p.returncode != 0:
            self.fail("git %s failed: %s" % (" ".join(args), p.stderr.strip()))
        return p.stdout

    def branch_of(self, path):
        return self.git("rev-parse", "--abbrev-ref", "HEAD", cwd=path).strip()

    def head_of(self, path=None):
        return self.git("rev-parse", "HEAD", cwd=path or self.repo).strip()

    def state(self, path=None):
        """Everything a config write would perturb: status, HEAD, refs."""
        cwd = path or self.repo
        return (
            self.git("status", "--porcelain", cwd=cwd),
            self.git("rev-parse", "HEAD", cwd=cwd),
            self.git("for-each-ref", "--format=%(refname) %(objectname)", cwd=cwd),
        )


class CreateTest(WktreeRepoCase):
    def test_new_branch_worktree_is_created_and_source_is_untouched(self):
        status_before, head_before, refs_before = self.state()
        result = wktree.create(cwd=self.repo, branch="feature-x")
        self.assertTrue(result["created"])
        self.assertTrue(result["new_branch"])
        self.assertTrue(os.path.isdir(result["path"]))
        self.assertEqual(self.branch_of(result["path"]), "feature-x")
        self.assertEqual(self.head_of(result["path"]), self.head_of())

        status_after, head_after, refs_after = self.state()
        self.assertEqual(status_after, status_before)  # working tree untouched
        self.assertEqual(head_after, head_before)  # main checkout not moved
        added = set(refs_after.splitlines()) - set(refs_before.splitlines())
        removed = set(refs_before.splitlines()) - set(refs_after.splitlines())
        self.assertEqual(removed, set())
        # The one allowed ref change is the new branch itself.
        self.assertEqual(
            added,
            {"refs/heads/feature-x %s" % head_before.strip()},
        )

    def test_existing_branch_is_checked_out_not_recreated(self):
        self.git("branch", "already-here", cwd=self.repo)
        result = wktree.create(cwd=self.repo, branch="already-here")
        self.assertFalse(result["new_branch"])
        self.assertEqual(self.branch_of(result["path"]), "already-here")
        self.assertIn("already-here", result["git_argv"])

    def test_from_pins_the_base_commit(self):
        first = self.head_of()
        with open(os.path.join(self.repo, "b.txt"), "w") as f:
            f.write("two\n")
        self.git("add", "b.txt", cwd=self.repo)
        self.git("commit", "-q", "-m", "second", cwd=self.repo)
        result = wktree.create(cwd=self.repo, branch="from-first", base=first)
        self.assertEqual(result["base_sha"], first)
        self.assertEqual(self.head_of(result["path"]), first)

    def test_default_path_is_a_sibling(self):
        result = wktree.create(cwd=self.repo, branch="sibling")
        self.assertEqual(os.path.dirname(result["path"]), os.path.dirname(self.repo))
        self.assertTrue(os.path.basename(result["path"]).startswith("repo-sibling"))

    def test_path_collision_gets_a_suffix(self):
        first = wktree.create(cwd=self.repo, branch="collide")
        second = wktree.create(cwd=self.repo, branch="collide2")
        self.assertNotEqual(first["path"], second["path"])
        self.assertTrue(os.path.isdir(second["path"]))

    def test_dry_run_touches_nothing(self):
        before = self.state()
        result = wktree.create(cwd=self.repo, branch="dry", dry_run=True)
        self.assertFalse(result["created"])
        self.assertFalse(os.path.exists(result["path"]))
        self.assertEqual(self.state(), before)
        self.assertIn("worktree", result["git_argv"][:2])

    def test_existing_target_path_is_a_usage_error(self):
        target = os.path.join(self.tmp, "occupied")
        os.makedirs(target)
        with self.assertRaises(wktree.WktreeError) as ctx:
            wktree.create(cwd=self.repo, branch="x", path=target)
        self.assertEqual(ctx.exception.code, wktree.EXIT_USAGE)

    def test_invalid_branch_name_is_a_usage_error(self):
        with self.assertRaises(wktree.WktreeError) as ctx:
            wktree.create(cwd=self.repo, branch="bad name with spaces")
        self.assertEqual(ctx.exception.code, wktree.EXIT_USAGE)

    def test_not_a_repo_is_environment_error(self):
        with self.assertRaises(wktree.WktreeError) as ctx:
            wktree.create(cwd=self.tmp, branch="nope")
        self.assertEqual(ctx.exception.code, wktree.EXIT_ENV)


class RemoveTest(WktreeRepoCase):
    def test_remove_linked_worktree(self):
        made = wktree.create(cwd=self.repo, branch="gone-soon")
        result = wktree.remove(self.repo, made["path"])
        self.assertTrue(result["removed"])
        self.assertFalse(os.path.exists(made["path"]))
        self.assertEqual(len(wktree.worktrees(self.repo)), 1)

    def test_remove_by_branch_name(self):
        wktree.create(cwd=self.repo, branch="by-name")
        result = wktree.remove(self.repo, "by-name")
        self.assertTrue(result["removed"])
        self.assertEqual(len(wktree.worktrees(self.repo)), 1)

    def test_main_worktree_is_refused(self):
        with self.assertRaises(wktree.WktreeError) as ctx:
            wktree.remove(self.repo, self.repo)
        self.assertEqual(ctx.exception.code, wktree.EXIT_USAGE)
        self.assertIn("main worktree", str(ctx.exception))

    def test_unknown_target_is_refused(self):
        with self.assertRaises(wktree.WktreeError) as ctx:
            wktree.remove(self.repo, "no-such-worktree")
        self.assertEqual(ctx.exception.code, wktree.EXIT_USAGE)

    def test_dirty_worktree_needs_force(self):
        made = wktree.create(cwd=self.repo, branch="dirty")
        with open(os.path.join(made["path"], "untracked.txt"), "w") as f:
            f.write("x\n")
        with self.assertRaises(wktree.WktreeError):
            wktree.remove(self.repo, made["path"])
        self.assertTrue(os.path.isdir(made["path"]))
        result = wktree.remove(self.repo, made["path"], force=True)
        self.assertTrue(result["removed"])
        self.assertFalse(os.path.exists(made["path"]))


class ListAndCliTest(WktreeRepoCase):
    def test_list_marks_the_main_worktree(self):
        wktree.create(cwd=self.repo, branch="listed")
        entries = wktree.worktrees(self.repo)
        self.assertGreaterEqual(len(entries), 2)
        self.assertEqual(os.path.realpath(str(entries[0]["path"])), self.repo)

    def test_cli_json_create_then_list(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = wktree.main(["create", "--cwd", self.repo, "--json", "cli-made"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["schema"], wktree._SCHEMA)
        self.assertEqual(payload["branch"], "cli-made")
        self.assertTrue(payload["created"])
        self.assertTrue(os.path.isdir(payload["path"]))

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = wktree.main(["list", "--cwd", self.repo, "--json"])
        self.assertEqual(code, 0)
        listed = json.loads(out.getvalue())["worktrees"]
        paths = {os.path.realpath(str(item["path"])) for item in listed}
        self.assertIn(os.path.realpath(payload["path"]), paths)
        self.assertTrue(listed[0]["main"])

    def test_cli_dry_run_prints_without_creating(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = wktree.main(["create", "--cwd", self.repo, "--dry-run", "not-yet"])
        self.assertEqual(code, 0)
        self.assertIn("would create:", out.getvalue())
        self.assertFalse(any("not-yet" in e.get("branch", "") for e in wktree.worktrees(self.repo)))

    def test_cli_reports_usage_errors_as_64(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = wktree.main(["remove", "--cwd", self.repo, "missing"])
        self.assertEqual(code, wktree.EXIT_USAGE)
        self.assertIn("wktree:", err.getvalue())

    def test_no_subcommand_prints_help_with_usage_code(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = wktree.main([])
        self.assertEqual(code, wktree.EXIT_USAGE)
        self.assertIn("usage: wktree", out.getvalue())


class InstallSkillTest(WktreeRepoCase):
    """The slash command is a skill file; install writes only inside the project."""

    def test_install_writes_skill_and_resolves_the_command(self):
        result = wktree.install_skill(project_dir=self.repo)
        self.assertTrue(result["written"])
        self.assertTrue(os.path.isfile(result["file"]))
        self.assertTrue(result["file"].startswith(self.repo + os.sep))
        with open(result["file"], encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("wktree-manager", text)
        self.assertNotIn("{{WKTREE_CMD}}", text)
        self.assertIn("--create", text)
        self.assertIn(result["command"], text)

    def test_install_refuses_to_overwrite_without_force(self):
        wktree.install_skill(project_dir=self.repo)
        with self.assertRaises(wktree.WktreeError) as ctx:
            wktree.install_skill(project_dir=self.repo)
        self.assertEqual(ctx.exception.code, wktree.EXIT_USAGE)
        self.assertIn("--force", str(ctx.exception))

    def test_install_force_overwrites(self):
        first = wktree.install_skill(project_dir=self.repo)
        with open(first["file"], "w", encoding="utf-8") as fh:
            fh.write("stale")
        second = wktree.install_skill(project_dir=self.repo, force=True)
        self.assertTrue(second["existed"])
        with open(second["file"], encoding="utf-8") as fh:
            self.assertIn("wktree-manager", fh.read())

    def test_install_dry_run_writes_nothing(self):
        result = wktree.install_skill(project_dir=self.repo, dry_run=True)
        self.assertFalse(result["written"])
        self.assertFalse(os.path.exists(result["file"]))


    def test_user_scope_uses_the_agents_home(self):
        agents = os.path.join(self.tmp, "agents-home")
        with unittest.mock.patch.dict(os.environ, {"DSH_AGENTS_HOME": agents}):
            result = wktree.install_skill(user=True)
        self.assertEqual(result["scope"], "user")
        self.assertEqual(
            os.path.realpath(result["file"]),
            os.path.realpath(os.path.join(agents, "skills", "wktree-manager", "SKILL.md")),
        )
        self.assertTrue(os.path.isfile(result["file"]))

    def test_project_and_user_are_mutually_exclusive(self):
        with self.assertRaises(wktree.WktreeError) as ctx:
            wktree.install_skill(project_dir=self.repo, user=True)
        self.assertEqual(ctx.exception.code, wktree.EXIT_USAGE)

    def test_install_never_writes_the_dsh_home(self):
        result = wktree.install_skill(project_dir=self.repo)
        self.assertNotIn(os.path.expanduser("~/.dsh"), os.path.realpath(result["file"]))
        self.assertIn(os.path.join(".dsh", "skills"), result["file"])

    def test_cli_install_json(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = wktree.main(["install", "--project", self.repo, "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["schema"], "wktree.install@1")
        self.assertTrue(os.path.isfile(payload["file"]))


if __name__ == "__main__":
    unittest.main()
