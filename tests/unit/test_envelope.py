"""The envelope's planning/evidence logic, without starting a host."""

import contextlib
import io
import json
import os
import unittest
import unittest.mock

from worktree_plus import envelope, wktree

from worktree_plus.envelope import _sh

from tests.unit.test_wktree import WktreeRepoCase


class EnvelopeCase(WktreeRepoCase):
    def setUp(self):
        super().setUp()
        self.state = os.path.join(self.tmp, "state")
        self.env_patch = unittest.mock.patch.dict(os.environ, {"XDG_STATE_HOME": self.state})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    def write(self, rel, text=""):
        path = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path


class StateDirTest(EnvelopeCase):
    def test_state_dir_is_stable_and_outside_the_worktree(self):
        a = envelope.state_dir(self.repo)
        b = envelope.state_dir(self.repo)
        self.assertEqual(a, b)
        self.assertTrue(a.startswith(os.path.join(self.state, "wktree")))
        self.assertNotIn(self.repo, os.path.realpath(a))

    def test_unknown_axis_is_a_usage_error(self):
        with self.assertRaises(envelope.EnvelopeError) as ctx:
            envelope.plan(self.repo, ["mcp", "nope"])
        self.assertEqual(ctx.exception.code, 64)


class PlanTest(EnvelopeCase):
    def test_project_overlays_are_the_carrier(self):
        a = self.write(".dsh/a.patch.yml", "[]\n")
        b = self.write(".dsh/b.patch.yml", "[]\n")
        self.write(".dsh/hooks.json", "{}\n")
        p = envelope.plan(self.repo)
        self.assertEqual(p["overlays"], [a, b])
        self.assertNotIn("generated_overlay", p)
        self.assertEqual(p["hooks_json"], os.path.join(self.repo, ".dsh", "hooks.json"))

    def test_no_overlay_is_generated_for_hooks(self):
        self.write(".dsh/hooks.json", "{}\n")
        p = envelope.plan(self.repo)
        self.assertEqual(p["overlays"], [])
        self.assertNotIn("generated_overlay", p)

    def test_no_dsh_dir_means_no_overlays(self):
        p = envelope.plan(self.repo)
        self.assertEqual(p["overlays"], [])
        self.assertIsNone(p["hooks_json"])


class PrepareTest(EnvelopeCase):
    def test_prepare_creates_private_dirs_and_scripts(self):
        self.write(".dsh/x.patch.yml", "[]\n")
        p = envelope.prepare(self.repo)
        for key in ("home", "agents"):
            path = str(p[key])
            self.assertTrue(os.path.isdir(path))
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o700)
        for key in ("env_file", "launch_file"):
            self.assertTrue(os.path.isfile(str(p[key])))
        self.assertTrue(os.path.isfile(os.path.join(str(p["state_dir"]), "plan.json")))

    def test_launch_script_carries_the_envelope(self):
        overlay = self.write(".dsh/x.patch.yml", "[]\n")
        p = envelope.prepare(self.repo)
        with open(str(p["env_file"]), encoding="utf-8") as fh:
            env_text = fh.read()
        self.assertIn("export DSH_HOME=%s" % _sh(str(p["home"])), env_text)
        self.assertIn("export DSH_AGENTS_HOME=%s" % _sh(str(p["agents"])), env_text)
        with open(str(p["launch_file"]), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn(". %s" % _sh(str(p["env_file"])), text)
        self.assertIn("--patch %s" % _sh(overlay), text)
        self.assertIn("--no-open", text)
        self.assertEqual(os.stat(str(p["launch_file"])).st_mode & 0o777, 0o700)

    def test_prepare_seeds_a_workspace_registration(self):
        p = envelope.prepare(self.repo)
        store = os.path.join(str(p["home"]), "storages", "workspace.json")
        with open(store, encoding="utf-8") as fh:
            data = json.load(fh)
        ids = data["global"]["workspaceIds"]
        self.assertEqual(len(ids), 1)
        self.assertEqual(data["tables"]["workspaces"][ids[0]]["path"], self.repo)

    def test_seed_is_idempotent_and_does_not_clobber_a_host_file(self):
        p = envelope.prepare(self.repo)
        store = os.path.join(str(p["home"]), "storages", "workspace.json")
        with open(store, encoding="utf-8") as fh:
            first = fh.read()
        envelope.prepare(self.repo)
        with open(store, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), first)

    def test_minus_removes_the_state_dir(self):
        p = envelope.prepare(self.repo)
        state = str(p["state_dir"])
        self.assertTrue(os.path.isdir(state))
        result = envelope.minus(self.repo)
        self.assertTrue(result["existed"])
        self.assertTrue(result["removed"])
        self.assertFalse(os.path.exists(state))
        again = envelope.minus(self.repo)
        self.assertFalse(again["existed"])


def _probe_result(worktree, home, agents, **over):
    base = {
        "environ": {"DSH_HOME": home, "DSH_AGENTS_HOME": agents},
        "cwd": worktree,
        "argv": ["dsh", "web", "--patch", "/x.patch.yml", "--port", "18400", "--no-open"],
        "listening": True,
        "boot_seconds": 1.0,
        "log_text": "",
        "home_before": {"cordis.patch.yml": [1, 10], "profiles": [2, 20], "skills": [3, 30]},
        "home_after": {"cordis.patch.yml": [1, 10], "profiles": [2, 20], "skills": [3, 30]},
    }
    base.update(over)
    return base


class EvidenceTest(EnvelopeCase):
    def test_clean_envelope_passes_every_configured_axis(self):
        p = envelope.prepare(self.repo)
        rows = envelope.evidence(p, _probe_result(self.repo, str(p["home"]), str(p["agents"])))
        by_axis = {row["axis"]: row for row in rows}
        for axis in ("dsh-home", "agents", "mcp", "sandbox", "credentials", "config-surface"):
            self.assertEqual(by_axis[axis]["status"], "pass", axis)
        self.assertEqual(by_axis["hooks"]["status"], "skip")

    def test_hooks_json_without_a_mounting_overlay_is_skip(self):
        self.write(".dsh/hooks.json", "{}\n")
        p = envelope.prepare(self.repo)
        rows = {row["axis"]: row for row in envelope.evidence(p, _probe_result(self.repo, str(p["home"]), str(p["agents"])))}
        self.assertEqual(rows["hooks"]["status"], "skip")

    def test_hooks_json_mounted_by_an_overlay_passes(self):
        hooks = self.write(".dsh/hooks.json", "{}\n")
        self.write(".dsh/mount.patch.yml", "- id: h\n  config:\n    configPath: %s\n" % hooks)
        p = envelope.prepare(self.repo)
        rows = {row["axis"]: row for row in envelope.evidence(p, _probe_result(self.repo, str(p["home"]), str(p["agents"])))}
        self.assertEqual(rows["hooks"]["status"], "pass")

    def test_wrong_home_and_agents_fail(self):
        p = envelope.prepare(self.repo)
        rows = envelope.evidence(p, _probe_result(self.repo, "/someone/else", "/other/agents"))
        by_axis = {row["axis"]: row for row in rows}
        self.assertEqual(by_axis["dsh-home"]["status"], "fail")
        self.assertEqual(by_axis["agents"]["status"], "fail")

    def test_wrong_cwd_fails_the_sandbox_axis(self):
        p = envelope.prepare(self.repo)
        rows = envelope.evidence(p, _probe_result("/elsewhere", str(p["home"]), str(p["agents"])))
        self.assertEqual({row["axis"]: row for row in rows}["sandbox"]["status"], "fail")

    def test_shared_home_changed_fails_the_config_surface(self):
        p = envelope.prepare(self.repo)
        result = _probe_result(self.repo, str(p["home"]), str(p["agents"]))
        result["home_after"] = dict(result["home_before"], profiles=[99, 20])
        rows = envelope.evidence(p, result)
        self.assertEqual({row["axis"]: row for row in rows}["config-surface"]["status"], "fail")

    def test_the_injected_key_is_not_counted_as_a_leak(self):
        p = envelope.prepare(self.repo)
        result = _probe_result(self.repo, str(p["home"]), str(p["agents"]))
        result["environ"]["DEEPSEEK_API_KEY"] = "-".join(("sk", "test"))
        result["injected"] = True
        rows = {row["axis"]: row for row in envelope.evidence(p, result)}
        self.assertEqual(rows["credentials"]["status"], "pass")

    def test_an_unexpected_key_fails_the_credentials_axis(self):
        p = envelope.prepare(self.repo)
        result = _probe_result(self.repo, str(p["home"]), str(p["agents"]))
        result["environ"]["OPENAI_API_KEY"] = "-".join(("sk", "other"))
        rows = {row["axis"]: row for row in envelope.evidence(p, result)}
        self.assertEqual(rows["credentials"]["status"], "fail")

    def test_a_boot_error_fails_the_boot_axis(self):
        p = envelope.prepare(self.repo)
        result = _probe_result(self.repo, str(p["home"]), str(p["agents"]))
        result["log_text"] = (
            "dsh: warning: 1 entry did not activate\n"
            "wktree-hooks (@deepseek-ai/dsh-hooks-claude-code): failed to import: "
            "ERR_MODULE_NOT_FOUND\n"
        )
        rows = {row["axis"]: row for row in envelope.evidence(p, result)}
        self.assertEqual(rows["boot"]["status"], "fail")
        self.assertIn("did not activate", rows["boot"]["observed"])

    def test_a_host_that_never_started_fails_the_boot_axis(self):
        p = envelope.prepare(self.repo)
        result = _probe_result(self.repo, str(p["home"]), str(p["agents"]))
        result["listening"] = False
        result["boot_seconds"] = None
        rows = envelope.evidence(p, result)
        by_axis = {row["axis"]: row for row in rows}
        self.assertEqual(by_axis["boot"]["status"], "fail")
        self.assertIn("host did not start", by_axis["boot"]["observed"])
        self.assertIn("listening=False", by_axis["boot"]["observed"])
        self.assertIn("boot_seconds=None", by_axis["boot"]["observed"])
        # `plus` derives ok (and therefore exit code) from the rows: any fail
        # row means ok=false / exit 1.
        self.assertFalse(all(row["status"] != "fail" for row in rows))

    def test_a_traceback_in_the_boot_log_fails_the_boot_axis(self):
        p = envelope.prepare(self.repo)
        result = _probe_result(self.repo, str(p["home"]), str(p["agents"]))
        result["log_text"] = (
            "Traceback (most recent call last):\n"
            '  File "/x/server.js", line 1, in <module>\n'
            "TypeError: x.flatMap is not a function\n"
        )
        rows = {row["axis"]: row for row in envelope.evidence(p, result)}
        self.assertEqual(rows["boot"]["status"], "fail")
        self.assertIn("failed entr", rows["boot"]["observed"])

    def test_a_failed_hooks_entry_fails_the_hooks_axis(self):
        self.write(".dsh/hooks.json", "{}\n")
        p = envelope.prepare(self.repo)
        result = _probe_result(self.repo, str(p["home"]), str(p["agents"]))
        result["log_text"] = "wktree-hooks (@deepseek-ai/dsh-hooks-claude-code): failed to import: ERR_MODULE_NOT_FOUND\n"
        rows = {row["axis"]: row for row in envelope.evidence(p, result)}
        self.assertEqual(rows["hooks"]["status"], "fail")

    def test_host_browser_session_grant_is_not_credential_material(self):
        p = envelope.prepare(self.repo)
        with open(os.path.join(str(p["home"]), ".credentials.yaml"), "w", encoding="utf-8") as fh:
            fh.write("version: 1\nrecords:\n  client-connection/browser-session:\n    kind: grant\n")
        rows = {row["axis"]: row for row in envelope.evidence(p, _probe_result(self.repo, str(p["home"]), str(p["agents"])))}
        self.assertEqual(rows["credentials"]["status"], "pass")

    def test_credential_material_in_the_envelope_fails(self):
        p = envelope.prepare(self.repo)
        d = os.path.join(str(p["home"]), "llm-deepseek")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "files-v3.json"), "w", encoding="utf-8") as fh:
            fh.write('{"api_key": "%s"}' % "-".join(("sk", "test")))
        rows = envelope.evidence(p, _probe_result(self.repo, str(p["home"]), str(p["agents"])))
        self.assertEqual({row["axis"]: row for row in rows}["credentials"]["status"], "fail")


class AxisFilterTest(EnvelopeCase):
    def test_removing_an_axis_removes_its_evidence(self):
        p = envelope.prepare(self.repo, ["dsh-home"])
        rows = envelope.evidence(p, _probe_result(self.repo, str(p["home"]), str(p["agents"])))
        axes = {row["axis"] for row in rows}
        self.assertEqual(axes, {"dsh-home", "boot", "config-surface"})

    def test_default_plan_keeps_every_axis(self):
        p = envelope.prepare(self.repo)
        rows = envelope.evidence(p, _probe_result(self.repo, str(p["home"]), str(p["agents"])))
        axes = {row["axis"] for row in rows}
        for axis in envelope.AXES:
            self.assertIn(axis, axes)


class CredentialGateTest(EnvelopeCase):
    # Assembled at runtime: the source must not contain a credential-looking
    # literal (public-tree secret scans), the tests still use a fixed fake key.
    SECRET = "-".join(("sk", "test", "0123456789abcdef"))

    def test_enter_record_never_stores_the_secret(self):
        state = os.path.join(self.tmp, "st")
        rec = envelope.credential_enter(state, self.SECRET, model="deepseek-flash", ttl_hours=6)
        with open(rec["file"], encoding="utf-8") as fh:
            text = fh.read()
        self.assertNotIn(self.SECRET, text)
        self.assertIn(envelope.fingerprint(self.SECRET), text)
        self.assertEqual(os.stat(rec["file"]).st_mode & 0o777, 0o600)
        data = json.loads(text)
        self.assertEqual(data["ttl_hours"], 6)
        self.assertEqual(data["source_env"], envelope.SECRET_ENV)
        self.assertEqual(data["injected_env"], envelope.SECRET_ENV)

    def test_enter_record_names_the_source_and_injected_env(self):
        state = os.path.join(self.tmp, "st-src")
        rec = envelope.credential_enter(state, self.SECRET, source_env="TEST_KEY")
        with open(rec["file"], encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual(data["source_env"], "TEST_KEY")
        self.assertEqual(data["injected_env"], envelope.SECRET_ENV)
        self.assertNotIn("env_name", data)

    def test_exit_finds_a_planted_secret(self):
        state = os.path.join(self.tmp, "st")
        os.makedirs(state)
        envelope.credential_enter(state, self.SECRET)
        planted = os.path.join(state, "leak.txt")
        with open(planted, "w", encoding="utf-8") as fh:
            fh.write("token=" + self.SECRET)
        rec = envelope.credential_exit(state, self.SECRET, roots=[state])
        self.assertIn(planted, rec["residue"])
        self.assertTrue(rec["paired_with_entry"])
        with open(rec["file"], encoding="utf-8") as fh:
            self.assertNotIn(self.SECRET, fh.read())

    def test_clean_exit_pairs_and_leaves_no_residue(self):
        state = os.path.join(self.tmp, "st")
        envelope.credential_enter(state, self.SECRET)
        rec = envelope.credential_exit(state, self.SECRET, roots=[state])
        self.assertEqual(rec["residue"], [])
        self.assertTrue(rec["paired_with_entry"])

    def test_exit_without_entry_is_unpaired(self):
        state = os.path.join(self.tmp, "st")
        os.makedirs(state)
        rec = envelope.credential_exit(state, self.SECRET, roots=[state])
        self.assertFalse(rec["paired_with_entry"])


class AuditFixTest(EnvelopeCase):
    """Regression tests for the envelope review fixes."""

    def test_minus_stops_the_host_recorded_in_the_envelope(self):
        import subprocess
        p = envelope.prepare(self.repo)
        proc = subprocess.Popen(["sleep", "300"], start_new_session=True)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        with open(os.path.join(str(p["state_dir"]), "host.pid"), "w", encoding="utf-8") as fh:
            fh.write(str(proc.pid))
        result = envelope.minus(self.repo)
        self.assertTrue(result["killed"])
        proc.wait(timeout=5)
        self.assertIsNotNone(proc.returncode)

    def test_minus_on_a_missing_path_is_a_clean_error(self):
        with self.assertRaises(envelope.EnvelopeError) as ctx:
            envelope.minus(os.path.join(self.tmp, "nope"))
        self.assertEqual(ctx.exception.code, 69)

    def test_minus_refuses_a_pid_whose_starttime_moved(self):
        import subprocess
        p = envelope.prepare(self.repo)
        proc = subprocess.Popen(["sleep", "300"], start_new_session=True)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        with open(os.path.join(str(p["state_dir"]), "host.pid"), "w", encoding="utf-8") as fh:
            fh.write("%d 1\n" % proc.pid)  # wrong starttime: stale identity
        result = envelope.minus(self.repo)
        self.assertTrue(result["stale"])
        self.assertFalse(result["killed"])
        self.assertIsNone(proc.poll())  # untouched
        proc.kill()

    def test_plaintext_with_an_old_mtime_is_found(self):
        state = os.path.join(self.tmp, "st2")
        os.makedirs(state)
        planted = os.path.join(state, "old.env")
        with open(planted, "w", encoding="utf-8") as fh:
            fh.write("K=" + CredentialGateTest.SECRET)
        os.utime(planted, (0, 0))
        self.assertIn(planted, envelope.find_plaintext(CredentialGateTest.SECRET, [state]))

    def test_a_secret_at_the_end_of_a_large_file_is_found(self):
        state = os.path.join(self.tmp, "st3")
        os.makedirs(state)
        big = os.path.join(state, "big.bin")
        with open(big, "wb") as fh:
            fh.write(b"x" * (3 << 20))
            fh.write(CredentialGateTest.SECRET.encode())
        self.assertIn(big, envelope.find_plaintext(CredentialGateTest.SECRET, [state]))

    def test_node_modules_is_skipped(self):
        state = os.path.join(self.tmp, "st4")
        os.makedirs(os.path.join(state, "node_modules"))
        planted = os.path.join(state, "node_modules", "leak.txt")
        with open(planted, "w", encoding="utf-8") as fh:
            fh.write(CredentialGateTest.SECRET)
        self.assertEqual(envelope.find_plaintext(CredentialGateTest.SECRET, [state]), [])

    def test_nested_roots_do_not_double_count(self):
        outer = os.path.join(self.tmp, "outer")
        inner = os.path.join(outer, "inner")
        os.makedirs(inner)
        planted = os.path.join(inner, "leak.txt")
        with open(planted, "w", encoding="utf-8") as fh:
            fh.write(CredentialGateTest.SECRET)
        hits = envelope.find_plaintext(CredentialGateTest.SECRET, [outer, inner])
        self.assertEqual(len(hits), 1)

    def test_redact_masks_tokens(self):
        self.assertNotIn("token=abcdef", envelope._redact("dsh web: http://x/?token=abcdef"))

    def test_config_surface_sees_a_new_top_level_file(self):
        home = os.path.join(self.tmp, "fakehome")
        os.makedirs(os.path.join(home, "profiles"))
        with unittest.mock.patch.dict(os.environ, {"_WKTREE_REAL_DSH_HOME": home}):
            before = envelope._dsh_home_surface()
            with open(os.path.join(home, "newfile.yml"), "w", encoding="utf-8") as fh:
                fh.write("x")
            after = envelope._dsh_home_surface()
        self.assertNotEqual(before, after)

    def test_config_surface_ignores_storages_and_llm(self):
        home = os.path.join(self.tmp, "fakehome3")
        os.makedirs(os.path.join(home, "storages"))
        os.makedirs(os.path.join(home, "llm-deepseek"))
        with unittest.mock.patch.dict(os.environ, {"_WKTREE_REAL_DSH_HOME": home}):
            before = envelope._dsh_home_surface()
            for sub in ("storages", "llm-deepseek"):
                with open(os.path.join(home, sub, "x.json"), "w", encoding="utf-8") as fh:
                    fh.write("x")
            after = envelope._dsh_home_surface()
        self.assertEqual(before, after)

    def test_config_surface_ignores_runtime_dirs(self):
        home = os.path.join(self.tmp, "fakehome2")
        os.makedirs(os.path.join(home, "sessions"))
        with unittest.mock.patch.dict(os.environ, {"_WKTREE_REAL_DSH_HOME": home}):
            before = envelope._dsh_home_surface()
            with open(os.path.join(home, "sessions", "s.jsonl"), "w", encoding="utf-8") as fh:
                fh.write("x")
            after = envelope._dsh_home_surface()
        self.assertEqual(before, after)


class PlusExitCodeTest(EnvelopeCase):
    """`wktree plus` must return 1 (not 0) when the report is not ok."""

    def _fake_report(self, ok):
        return {
            "worktree": self.repo,
            "state_dir": os.path.join(self.tmp, "state"),
            "listening": False,
            "boot_seconds": None,
            "stopped": True,
            "rows": [
                {
                    "axis": "boot",
                    "status": "pass" if ok else "fail",
                    "strength": "effect",
                    "observed": "host did not start (listening=False, boot_seconds=None)",
                }
            ],
            "ok": ok,
            "launch": os.path.join(self.tmp, "state", "launch.sh"),
        }

    def test_plus_exits_1_when_the_probe_host_did_not_start(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), \
                unittest.mock.patch.object(wktree, "_require_procfs"), \
                unittest.mock.patch.object(
                    envelope, "plus", return_value=self._fake_report(False)):
            code = wktree.main(["plus", "--json"])
        self.assertEqual(code, wktree.EXIT_FAIL)
        payload = json.loads(out.getvalue())
        self.assertFalse(payload["ok"])


if __name__ == "__main__":
    unittest.main()
