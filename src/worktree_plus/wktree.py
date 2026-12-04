"""wktree — git worktrees, plus the isolation envelope that keeps them honest.

Plain verbs:
  * `create` never writes configuration; it only adds git's own worktree
    metadata (`.git/worktrees/<name>`).
  * `remove` refuses the main worktree and refuses a dirty worktree unless
    `--force` is given.
  * the caller (a slash command / agent) switches its own cwd using the
    printed `path`; this CLI cannot and does not change another process's cwd.

The isolation envelope (`plus`/`minus`, six axes, evidence read back from
/proc) lives in `worktree_plus.envelope`.  Keeping `create` free of any
configuration write is a deliberate boundary: a plain worktree must stay
indistinguishable from one made by hand.

Exit codes:
  0   ok
  1   git operation failed, or a `plus` evidence row failed
  2   argparse syntax error (unknown verb / bad flag)
  64  usage error (bad ref name, target exists, main worktree)
  69  environment not satisfied (not inside a git work tree, no /proc,
      non-Linux for plus/minus, no free port in 18400-18599)
  130 interrupted
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from typing import Dict, List, Optional

from . import __version__, envelope

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 64
EXIT_ENV = 69

_SCHEMA = "wktree.create@1"


class WktreeError(Exception):
    """A wktree failure carrying the process exit code to use."""

    def __init__(self, message: str, code: int = EXIT_FAIL) -> None:
        super().__init__(message)
        self.code = code


def _require_procfs() -> None:
    """plus/minus read kernel facts back from /proc; refuse loudly without it."""
    if not sys.platform.startswith("linux"):
        raise WktreeError(
            "plus/minus require Linux and /proc; create/list/remove work anywhere",
            EXIT_ENV,
        )
    if not os.path.isfile("/proc/self/stat"):
        raise WktreeError(
            "plus/minus require a mounted /proc (/proc/self/stat missing)", EXIT_ENV
        )


def _run(args: List[str], cwd: Optional[str] = None) -> str:
    p = subprocess.run(
        ["git", *args],
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if p.returncode != 0:
        detail = (p.stderr or p.stdout).strip().splitlines()
        reason = detail[-1] if detail else "no output"
        raise WktreeError(
            "git %s failed (%d): %s" % (" ".join(args), p.returncode, reason), EXIT_FAIL
        )
    return p.stdout


def _probe(args: List[str], cwd: Optional[str] = None) -> bool:
    p = subprocess.run(
        ["git", *args],
        cwd=cwd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return p.returncode == 0


def repo_root(cwd: Optional[str] = None) -> str:
    """Absolute path of the work tree containing `cwd` (or the process cwd)."""
    if not _probe(["rev-parse", "--is-inside-work-tree"], cwd):
        raise WktreeError("not inside a git work tree", EXIT_ENV)
    root = _run(["rev-parse", "--show-toplevel"], cwd).strip()
    if not root:
        raise WktreeError("not inside a git work tree", EXIT_ENV)
    return os.path.realpath(root)


def worktrees(cwd: Optional[str] = None) -> List[Dict[str, object]]:
    """Parsed `git worktree list --porcelain`.

    The first entry is the main worktree (git documents this ordering); every
    later entry is a linked worktree.
    """
    out = _run(["worktree", "list", "--porcelain"], cwd)
    entries: List[Dict[str, object]] = []
    cur: Dict[str, object] = {}
    for line in out.splitlines():
        if not line.strip():
            if cur:
                entries.append(cur)
                cur = {}
            continue
        key, _, value = line.partition(" ")
        if key == "worktree":
            cur["path"] = value
        elif key == "HEAD":
            cur["head"] = value
        elif key == "branch":
            cur["branch"] = value[len("refs/heads/"):] if value.startswith("refs/heads/") else value
        elif key == "detached":
            cur["detached"] = True
        elif key == "bare":
            cur["bare"] = True
        elif key == "locked":
            cur["locked"] = value or True
    if cur:
        entries.append(cur)
    return entries


def branch_exists(branch: str, cwd: Optional[str] = None) -> bool:
    return _probe(["rev-parse", "--verify", "--quiet", "refs/heads/" + branch], cwd)


def check_ref(branch: str, cwd: Optional[str] = None) -> None:
    p = subprocess.run(
        ["git", "check-ref-format", "--branch", branch],
        cwd=cwd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    if p.returncode != 0:
        raise WktreeError("invalid branch name: %r" % branch, EXIT_USAGE)


def auto_branch() -> str:
    return time.strftime("wt-%Y%m%d-%H%M%S")


def default_path(root: str, branch: str) -> str:
    """Sibling of the repo: `<repo>-<branch-slug>`, suffixed on collision."""
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", branch.replace("/", "-")).strip("-") or "worktree"
    parent = os.path.dirname(root)
    name = os.path.basename(root)
    cand = os.path.join(parent, "%s-%s" % (name, slug))
    n = 2
    while os.path.exists(cand):
        cand = os.path.join(parent, "%s-%s-%d" % (name, slug, n))
        n += 1
    return cand


def create(
    cwd: Optional[str] = None,
    branch: Optional[str] = None,
    base: Optional[str] = None,
    path: Optional[str] = None,
    dry_run: bool = False,
) -> Dict[str, object]:
    """Add a worktree. Never writes configuration; only git's own metadata."""
    root = repo_root(cwd)
    branch = branch or auto_branch()
    check_ref(branch, root)
    base = base or "HEAD"
    if not _probe(["rev-parse", "--verify", "--quiet", base + "^{commit}"], root):
        raise WktreeError("base does not name a commit: %r" % base, EXIT_USAGE)

    target = os.path.abspath(path) if path else default_path(root, branch)
    if os.path.exists(target):
        raise WktreeError("target path already exists: %s" % target, EXIT_USAGE)
    if not _probe(["rev-parse", "--verify", "--quiet", base], root):
        raise WktreeError("cannot resolve base: %r" % base, EXIT_USAGE)

    new_branch = not branch_exists(branch, root)
    args = ["worktree", "add"]
    if new_branch:
        args += ["-b", branch, target, base]
    else:
        args += [target, branch]

    base_sha = _run(["rev-parse", base], root).strip()
    base_subject = _run(["log", "-1", "--format=%s", base], root).strip()

    result: Dict[str, object] = {
        "schema": _SCHEMA,
        "action": "create",
        "root": root,
        "path": target,
        "branch": branch,
        "new_branch": new_branch,
        "base": base,
        "base_sha": base_sha,
        "base_subject": base_subject,
        "git_argv": ["git", *args],
        "dry_run": dry_run,
        "created": False,
    }
    if dry_run:
        return result

    _run(args, root)
    result["created"] = True
    return result


def _resolve_target(cwd: Optional[str], target: str) -> Dict[str, object]:
    root = repo_root(cwd)
    entries = worktrees(root)
    if not entries:
        raise WktreeError("git reported no worktrees", EXIT_ENV)

    want_path = os.path.realpath(target) if os.path.isabs(target) else None
    for entry in entries:
        path = os.path.realpath(str(entry["path"]))
        name = os.path.basename(path)
        if want_path is not None and path == want_path:
            return entry
        if entry.get("branch") == target:
            return entry
        if target in (path, name):
            return entry
    raise WktreeError("no registered worktree matches %r" % target, EXIT_USAGE)


def remove(cwd: Optional[str], target: str, force: bool = False, dry_run: bool = False) -> Dict[str, object]:
    """Remove a linked worktree. The main worktree is never removable."""
    root = repo_root(cwd)
    entries = worktrees(root)
    entry = _resolve_target(cwd, target)
    if entries and entry["path"] == entries[0]["path"]:
        raise WktreeError("refusing to remove the main worktree: %s" % entry["path"], EXIT_USAGE)

    path = str(entry["path"])
    args = ["worktree", "remove"]
    if force:
        args.append("--force")
    args.append(path)
    result: Dict[str, object] = {
        "schema": _SCHEMA,
        "action": "remove",
        "root": root,
        "path": path,
        "branch": entry.get("branch"),
        "git_argv": ["git", *args],
        "dry_run": dry_run,
        "removed": False,
    }
    if dry_run:
        return result
    _run(args, root)
    _run(["worktree", "prune"], root)
    result["removed"] = True
    return result


SKILL_NAME = "wktree-manager"


def skill_template() -> str:
    """Absolute path of the packaged SKILL.md for the slash command."""
    return os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "templates",
        "skills",
        SKILL_NAME,
        "SKILL.md",
    )


def default_cli_command() -> str:
    """The command line the skill should use to reach this CLI."""
    found = shutil.which("wktree")
    if found:
        return found
    src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return "PYTHONPATH=%s python3 -m worktree_plus.wktree" % src


def agents_home() -> str:
    """The shared agents root DSH scans for user-level skills."""
    return os.environ.get("DSH_AGENTS_HOME") or os.path.join(os.path.expanduser("~"), ".agents")


def install_skill(
    project_dir: Optional[str] = None,
    user: bool = False,
    force: bool = False,
    dry_run: bool = False,
) -> Dict[str, object]:
    """Copy the slash-command skill where DSH's skill provider will find it.

    * project scope (default): `<project>/.dsh/skills/<name>/SKILL.md` (root 100)
    * user scope (`--user`):  `<agentsHome>/skills/<name>/SKILL.md` (root 500)

    `~/.dsh` is never written; the user scope is the shared agents root, which
    is outside the DSH home by design.
    """
    if project_dir and user:
        raise WktreeError("--project and --user are mutually exclusive", EXIT_USAGE)
    if user:
        base = agents_home()
        scope = "user"
        target_dir = os.path.join(base, "skills", SKILL_NAME)
    else:
        project = os.path.abspath(project_dir) if project_dir else _repo_or_cwd()
        base = project
        scope = "project"
        target_dir = os.path.join(project, ".dsh", "skills", SKILL_NAME)
    target = os.path.join(target_dir, "SKILL.md")
    template = skill_template()
    if not os.path.isfile(template):
        raise WktreeError("skill template missing: %s" % template, EXIT_ENV)

    with open(template, encoding="utf-8") as fh:
        rendered = fh.read().replace("{{WKTREE_CMD}}", default_cli_command())

    existed = os.path.exists(target)
    if existed and not force:
        raise WktreeError(
            "%s already exists (pass --force to overwrite)" % target, EXIT_USAGE
        )
    result: Dict[str, object] = {
        "schema": "wktree.install@1",
        "action": "install",
        "scope": scope,
        "base": base,
        "skill_dir": target_dir,
        "file": target,
        "command": default_cli_command(),
        "existed": existed,
        "dry_run": dry_run,
        "written": False,
    }
    if dry_run:
        return result
    os.makedirs(target_dir, exist_ok=True)
    with open(target, "w", encoding="utf-8") as fh:
        fh.write(rendered)
    result["written"] = True
    return result


def _repo_or_cwd() -> str:
    try:
        return repo_root()
    except WktreeError:
        return os.getcwd()


def _print_human(result: Dict[str, object]) -> None:
    action = result.get("action")
    if action == "create":
        if result.get("dry_run"):
            print("would create: %s" % result["path"])
        else:
            print("worktree: %s" % result["path"])
        print("branch:   %s%s" % (result["branch"], "" if result.get("new_branch") else " (existing)"))
        print("base:     %s %s" % (str(result["base_sha"])[:12], result["base_subject"]))
        if not result.get("dry_run"):
            print("switch:   use the working_directory tool with this path")
        print("git:      %s" % " ".join(str(x) for x in result["git_argv"]))
    elif action == "remove":
        verb = "would remove" if result.get("dry_run") else "removed"
        print("%s: %s" % (verb, result["path"]))
        print("git: %s" % " ".join(str(x) for x in result["git_argv"]))
    elif action == "install":
        verb = "would install" if result.get("dry_run") else "installed"
        print("%s: %s" % (verb, result["file"]))
        print("scope:   %s (%s)" % (result["scope"], result["base"]))
        print("command: %s" % result["command"])
        print("invoke:  /wktree-manager --create")
    elif action == "list":
        for entry in result["worktrees"]:
            kind = "main" if entry.get("main") else "linked"
            print("%s  %-7s %s" % (entry.get("head", "")[:12], kind, entry["path"]))
            if entry.get("branch"):
                print("             branch %s" % entry["branch"])


def _cmd_create(args: argparse.Namespace) -> int:
    result = create(
        cwd=args.cwd,
        branch=args.branch,
        base=args.from_ref,
        path=args.path,
        dry_run=args.dry_run,
    )
    _emit(result, args)
    return EXIT_OK


def _cmd_remove(args: argparse.Namespace) -> int:
    result = remove(args.cwd, args.target, force=args.force, dry_run=args.dry_run)
    _emit(result, args)
    return EXIT_OK


def _split_axes(text: Optional[str]) -> Optional[List[str]]:
    if not text:
        return None
    return [part.strip() for part in text.split(",") if part.strip()]


def _cmd_plus(args: argparse.Namespace) -> int:
    _require_procfs()
    secret = None
    if args.credential_env:
        secret = os.environ.get(args.credential_env)
        if not secret:
            print("wktree: %s is empty or unset in this shell" % args.credential_env, file=sys.stderr)
            return EXIT_USAGE
    report = envelope.plus(
        worktree=args.path,
        axes=_split_axes(args.axes),
        secret=secret,
        secret_env=args.credential_env if secret else None,
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print("worktree: %s" % report["worktree"])
        print("state:    %s" % report["state_dir"])
        print(
            "probe:    listening=%s boot=%ss stopped=%s"
            % (report["listening"], report["boot_seconds"], report["stopped"])
        )
        print("")
        print("%-14s %-6s %-8s %s" % ("axis", "status", "strength", "observed"))
        for row in report["rows"]:
            print("%-14s %-6s %-8s %s" % (row["axis"], row["status"], row["strength"], row["observed"]))
        print("")
        print("evidence: %s" % os.path.join(report["state_dir"], "evidence.json"))
        print("launch:   bash %s" % report["launch"])
    return EXIT_OK if report["ok"] else EXIT_FAIL


def _cmd_minus(args: argparse.Namespace) -> int:
    _require_procfs()
    result = envelope.minus(worktree=args.path)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print("%s %s" % ("removed" if result["removed"] else "still present:", result["state_dir"]))
        if result["killed"]:
            print("stopped a host recorded in the envelope")
    return EXIT_OK if result["removed"] else EXIT_FAIL


def _cmd_install(args: argparse.Namespace) -> int:
    result = install_skill(
        project_dir=args.project, user=args.user, force=args.force, dry_run=args.dry_run
    )
    _emit(result, args)
    return EXIT_OK


def _cmd_list(args: argparse.Namespace) -> int:
    root = repo_root(args.cwd)
    entries = worktrees(root)
    out = []
    for i, entry in enumerate(entries):
        item = dict(entry)
        item["main"] = i == 0
        out.append(item)
    result: Dict[str, object] = {
        "schema": _SCHEMA,
        "action": "list",
        "root": root,
        "worktrees": out,
    }
    _emit(result, args)
    return EXIT_OK


def _emit(result: Dict[str, object], args: argparse.Namespace) -> None:
    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        _print_human(result)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="wktree",
        description="Native git worktrees, plus a verifiable isolation envelope.",
    )
    p.add_argument(
        "--version",
        action="version",
        version="wktree %s (create/remove/list/plus/minus/install)" % __version__,
    )
    sub = p.add_subparsers(dest="command")

    c = sub.add_parser("create", help="add a worktree (native git semantics; writes no config)")
    c.add_argument("branch", nargs="?", help="branch to create or check out (default: wt-<timestamp>)")
    c.add_argument("--from", dest="from_ref", help="base commit-ish (default: HEAD)")
    c.add_argument("--path", help="target directory (default: sibling <repo>-<branch>)")
    c.add_argument("--cwd", help="run as if started in this directory")
    c.add_argument("--dry-run", action="store_true", help="print the git command without running it")
    c.add_argument("--json", action="store_true")
    c.set_defaults(func=_cmd_create)

    r = sub.add_parser("remove", help="remove a linked worktree (never the main one)")
    r.add_argument("target", help="worktree path, directory name, or branch")
    r.add_argument("--force", action="store_true", help="remove even when dirty")
    r.add_argument("--cwd")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--json", action="store_true")
    r.set_defaults(func=_cmd_remove)

    pl = sub.add_parser("plus", help="build the isolation envelope and verify each axis")
    pl.add_argument("--path", help="worktree to isolate (default: this checkout)")
    pl.add_argument("--axes", help="comma list (default: all): %s" % ",".join(envelope.AXES))
    pl.add_argument(
        "--credential-env",
        nargs="?",
        const=envelope.SECRET_ENV,
        default=None,
        help="read a test key from this env var and run the two-way gate (never stored)",
    )
    pl.add_argument("--json", action="store_true")
    pl.set_defaults(func=_cmd_plus)

    mi = sub.add_parser("minus", help="remove the isolation envelope")
    mi.add_argument("--path")
    mi.add_argument("--json", action="store_true")
    mi.set_defaults(func=_cmd_minus)

    i = sub.add_parser("install", help="install the /wktree-manager skill into a project")
    i.add_argument("--project", help="project directory (default: this repo)")
    i.add_argument("--user", action="store_true", help="install for every project (<agentsHome>/skills)")
    i.add_argument("--force", action="store_true", help="overwrite an existing skill file")
    i.add_argument("--dry-run", action="store_true")
    i.add_argument("--json", action="store_true")
    i.set_defaults(func=_cmd_install)

    l = sub.add_parser("list", help="list worktrees")
    l.add_argument("--cwd")
    l.add_argument("--json", action="store_true")
    l.set_defaults(func=_cmd_list)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return EXIT_USAGE
    try:
        return args.func(args)
    except (WktreeError, envelope.EnvelopeError) as exc:
        print("wktree: %s" % exc, file=sys.stderr)
        return exc.code
    except KeyboardInterrupt:
        print("wktree: interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
