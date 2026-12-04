"""The isolation envelope for one worktree.

Six axes, two carriers, three environment variables:

  carrier 1  a private DSH home (`DSH_HOME`) + a private agents root
             (`DSH_AGENTS_HOME`) -> dsh-home, agents, credentials
  carrier 2  the project's own `--patch` overlays, applied on top of the
             private home's stock profile -> mcp, hooks
  cwd        the session runs in the worktree -> sandbox root

`plus` builds the carriers and *verifies* them by starting a throwaway host in
the envelope and reading kernel facts back from `/proc`.  `minus` removes the
carriers.  Nothing is written to `~/.dsh`; the verification compares the config
surface of `~/.dsh` before and after to prove it.

Strength vocabulary (docs/wktree.md): every row states what it
excludes.  `effect` rows read the running process; `carrier` rows read what the
process was started with.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import uuid
from typing import Dict, List, Optional

SCHEMA_PLUS = "wktree.plus@1"
AXES = ("dsh-home", "agents", "mcp", "hooks", "sandbox", "credentials")
PORT_MIN = 18400
PORT_MAX = 18599
BOOT_TIMEOUT = 40.0
SETTLE_SECONDS = 2.5
STOP_TIMEOUT = 8.0

_CFG_SURFACE = ("cordis.patch.yml", "profiles", "skills")
# The config surface is: top-level files (minus the runtime ones) + these dirs.
# Everything else in the home is written by the live host while `plus` runs, so
# judging it would produce false reds (storages/, llm-deepseek/, sessions/ ...).
_CFG_DIRS = ("profiles", "skills")
_RUNTIME_FILES = {".credentials.yaml", ".anonymous-user-id"}
SECRET_ENV = "DEEPSEEK_API_KEY"
_SCAN_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "dist", "build", "target",
                   "__pycache__", ".mypy_cache", ".pytest_cache", ".next", ".tox"}
_SCAN_CHUNK = 1 << 20


class EnvelopeError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def state_root() -> str:
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "wktree")


def _slug(text: str) -> str:
    out = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-")
    return out or "worktree"


def _git(args: List[str], cwd: str) -> str:
    try:
        p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise EnvelopeError("no such directory: %s" % cwd, 69) from exc
    except OSError as exc:
        raise EnvelopeError("cannot run git in %s: %s" % (cwd, exc), 69) from exc
    if p.returncode != 0:
        raise EnvelopeError("git %s failed: %s" % (" ".join(args), (p.stderr or "").strip()))
    return p.stdout.strip()


def worktree_root(path: Optional[str] = None) -> str:
    cwd = os.path.abspath(path or os.getcwd())
    try:
        return os.path.realpath(_git(["rev-parse", "--show-toplevel"], cwd))
    except EnvelopeError as exc:
        raise EnvelopeError("not inside a git work tree: %s" % exc, 69)


def state_dir(worktree: str) -> str:
    wt = os.path.realpath(worktree)
    try:
        branch = _git(["rev-parse", "--abbrev-ref", "HEAD"], wt) or "detached"
    except EnvelopeError:
        branch = "detached"
    digest = hashlib.sha256(wt.encode("utf-8")).hexdigest()[:8]
    return os.path.join(state_root(), "%s-%s-%s" % (_slug(os.path.basename(wt)), _slug(branch), digest))


def _overlays(worktree: str) -> List[str]:
    d = os.path.join(worktree, ".dsh")
    if not os.path.isdir(d):
        return []
    names = [n for n in sorted(os.listdir(d)) if n.endswith(".patch.yml")]
    return [os.path.join(d, n) for n in names]


def plan(worktree: str, axes: Optional[List[str]] = None) -> Dict[str, object]:
    """Everything `plus` will do, decided without writing anything."""
    wt = os.path.realpath(worktree)
    st = state_dir(wt)
    wanted = list(axes) if axes else list(AXES)
    unknown = [a for a in wanted if a not in AXES]
    if unknown:
        raise EnvelopeError("unknown axis/axes: %s (known: %s)" % (", ".join(unknown), ", ".join(AXES)), 64)
    hooks_json = os.path.join(wt, ".dsh", "hooks.json")
    overlays = _overlays(wt)
    return {
        "worktree": wt,
        "state_dir": st,
        "home": os.path.join(st, "dsh-home"),
        "agents": os.path.join(st, "agents"),
        "log": os.path.join(st, "probe.log"),
        "pid_file": os.path.join(st, "host.pid"),
        "env_file": os.path.join(st, "env.sh"),
        "launch_file": os.path.join(st, "launch.sh"),
        "overlays": overlays,
        "hooks_json": hooks_json if os.path.isfile(hooks_json) else None,
        "axes": wanted,
    }


def prepare(
    worktree: str, axes: Optional[List[str]] = None, credential_env: Optional[str] = None
) -> Dict[str, object]:
    p = plan(worktree, axes)
    st = str(p["state_dir"])
    for d in (st, str(p["home"]), str(p["agents"])):
        os.makedirs(d, mode=0o700, exist_ok=True)

    overlays = list(p["overlays"])
    _seed_workspace(p)

    patch_args = " ".join("--patch %s" % _sh(o) for o in overlays)
    with open(str(p["env_file"]), "w", encoding="utf-8") as fh:
        fh.write("# generated by wktree plus; source it, or run launch.sh\n")
        fh.write("export DSH_HOME=%s\n" % _sh(str(p["home"])))
        fh.write("export DSH_AGENTS_HOME=%s\n" % _sh(str(p["agents"])))
    with open(str(p["launch_file"]), "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\n# generated by wktree plus\n")
        fh.write("set -eu\n")
        fh.write(". %s\n" % _sh(str(p["env_file"])))
        fh.write("cd %s\n" % _sh(str(p["worktree"])))
        if credential_env:
            fh.write(': "${%s:?export it before launching; the envelope never stores it}"\n' % credential_env)
        fh.write(
            'printf "%%s %%s\\n" "$$" "$(awk \'{print $22}\' /proc/$$/stat 2>/dev/null || echo 0)" > %s\n'
            % _sh(str(p["pid_file"]))
        )
        fh.write('exec dsh web %s --port "${WKTREE_PORT:-18400}" --no-open "$@"\n' % patch_args)
    os.chmod(str(p["launch_file"]), 0o700)

    p["overlays"] = overlays
    with open(os.path.join(st, "plan.json"), "w", encoding="utf-8") as fh:
        json.dump(p, fh, indent=2, sort_keys=True)
    return p


def _seed_workspace(p: Dict[str, object]) -> None:
    """Register the worktree in the private home so the GUI has a workspace.

    A fresh home boots with `workspaceIds: []`; the Web directory picker is the
    only way to add one and it fails without a desktop, so a session can never
    be created. Seeding is idempotent and never overwrites a host-managed file.
    """
    home = str(p["home"])
    store = os.path.join(home, "storages", "workspace.json")
    worktree = str(p["worktree"])
    if os.path.exists(store):
        try:
            with open(store, encoding="utf-8") as fh:
                data = json.load(fh)
            if data.get("global", {}).get("workspaceIds"):
                return
        except (OSError, ValueError):
            pass
    wid = str(uuid.uuid5(uuid.NAMESPACE_URL, worktree))
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
    data = {
        "unit": {"name": "workspace", "version": 2},
        "global": {
            "initialized": True,
            "workspaceIds": [wid],
            "archivedSessionIds": [],
            "pinnedSessionIds": [],
        },
        "tables": {
            "workspaces": {
                wid: {
                    "path": worktree,
                    "title": os.path.basename(worktree),
                    "sessionIds": [],
                    "createdAt": stamp,
                    "updatedAt": stamp,
                }
            }
        },
    }
    os.makedirs(os.path.dirname(store), mode=0o700, exist_ok=True)
    with open(store, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


def _sh(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"



def _iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def fingerprint(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()[:12]


def credential_enter(
    state: str,
    secret: str,
    model: Optional[str] = None,
    ttl_hours: int = 24,
    purpose: str = "wktree plus probe",
    source_env: Optional[str] = None,
) -> Dict[str, object]:
    """Record the entry half of the two-way gate. Never stores the secret."""
    cred_dir = os.path.join(state, "credentials")
    os.makedirs(cred_dir, mode=0o700, exist_ok=True)
    record = {
        "schema": "wktree.credential-enter@1",
        "fingerprint": fingerprint(secret),
        # source_env: the shell variable named on the command line
        # (--credential-env); injected_env: the name the key reaches the probe
        # host under. They differ when --credential-env TEST_KEY is used.
        "source_env": source_env or SECRET_ENV,
        "injected_env": SECRET_ENV,
        "model": model,
        "ttl_hours": ttl_hours,
        "purpose": purpose,
        "entered_at": _iso(),
    }
    path = os.path.join(cred_dir, "enter-%s.json" % time.strftime("%Y%m%dT%H%M%S"))
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2, sort_keys=True)
    os.chmod(path, 0o600)
    record["file"] = path
    return record


def find_plaintext(secret: str, roots: List[str], since: Optional[float] = None) -> List[str]:
    """Files under *roots* whose bytes contain *secret* (bounded scan).

    Roots are deduped by realpath and nested roots are skipped, so one file is
    never counted twice. A root nested under another is only scanned once.
    """
    needle = secret.encode("utf-8")
    hits: List[str] = []
    seen: List[str] = []
    for root in sorted({os.path.realpath(r) for r in roots}, key=len):
        if any(root == other or root.startswith(other + os.sep) for other in seen):
            continue
        seen.append(root)
    for root in seen:
        if not root or not os.path.exists(root):
            continue
        for base, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in _SCAN_SKIP_DIRS]
            for name in files:
                path = os.path.join(base, name)
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                if since is not None and st.st_mtime < since:
                    continue
                try:
                    with open(path, "rb") as fh:
                        carry = b""
                        while True:
                            chunk = fh.read(_SCAN_CHUNK)
                            if not chunk:
                                break
                            if needle in carry + chunk:
                                hits.append(path)
                                break
                            carry = chunk[-(len(needle) - 1):] if len(needle) > 1 else b""
                except OSError:
                    continue
    return hits


def credential_exit(
    state: str,
    secret: str,
    roots: Optional[List[str]] = None,
    since: Optional[float] = None,
    window_roots: Optional[List[str]] = None,
) -> Dict[str, object]:
    """Record the exit half: search for the plaintext, then report what is left."""
    cred_dir = os.path.join(state, "credentials")
    os.makedirs(cred_dir, mode=0o700, exist_ok=True)
    enters = sorted(glob_name(cred_dir, "enter-*.json"))
    paired = False
    for path in enters:
        try:
            with open(path, encoding="utf-8") as fh:
                if json.load(fh).get("fingerprint") == fingerprint(secret):
                    paired = True
                    break
        except (OSError, ValueError):
            continue
    residue = find_plaintext(secret, roots or [state])
    if window_roots:
        residue = sorted(
            set(residue) | set(find_plaintext(secret, window_roots, since=since))
        )
    record = {
        "schema": "wktree.credential-exit@1",
        "fingerprint": fingerprint(secret),
        "exited_at": _iso(),
        "paired_with_entry": paired,
        "residue": residue,
    }
    path = os.path.join(cred_dir, "exit-%s.json" % time.strftime("%Y%m%dT%H%M%S"))
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2, sort_keys=True)
    os.chmod(path, 0o600)
    record["file"] = path
    return record


def glob_name(dir_path: str, pattern: str) -> List[str]:
    try:
        return [os.path.join(dir_path, n) for n in sorted(os.listdir(dir_path)) if fnmatch.fnmatch(n, pattern)]
    except OSError:
        return []


def _free_port() -> int:
    for port in range(PORT_MIN, PORT_MAX + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise EnvelopeError("no free port in %d-%d" % (PORT_MIN, PORT_MAX), 69)


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _read_environ(pid: int) -> Dict[str, str]:
    try:
        with open("/proc/%d/environ" % pid, "rb") as fh:
            raw = fh.read()
    except OSError:
        return {}
    out = {}
    for item in raw.split(b"\0"):
        if b"=" in item:
            key, _, value = item.partition(b"=")
            out[key.decode("utf-8", "replace")] = value.decode("utf-8", "replace")
    return out


def _read_link(pid: int, name: str) -> Optional[str]:
    try:
        return os.readlink("/proc/%d/%s" % (pid, name))
    except OSError:
        return None


def _dsh_home_surface() -> Dict[str, object]:
    """mtime+size of every file in the shared home, runtime dirs excluded.

    Sessions/logs/cache/state are runtime state of the live host and change
    constantly; they are not judged. Everything else is: a write to
    `cordis.patch.yml`, `profiles/`, `skills/`, or any new file at the top level
    shows up as a changed key.
    """
    home = os.environ.get("_WKTREE_REAL_DSH_HOME") or os.path.join(os.path.expanduser("~"), ".dsh")
    snap: Dict[str, object] = {}
    paths: List[str] = []
    try:
        for name in os.listdir(home):
            path = os.path.join(home, name)
            if os.path.isfile(path) and name not in _RUNTIME_FILES:
                paths.append(path)
    except OSError:
        pass
    for sub in _CFG_DIRS:
        for base, _dirs, files in os.walk(os.path.join(home, sub)):
            paths.extend(os.path.join(base, name) for name in files)
    for path in paths:
        try:
            st = os.stat(path)
        except OSError:
            continue
        snap[os.path.relpath(path, home)] = [st.st_mtime_ns, st.st_size]
    return snap


def probe(p: Dict[str, object], timeout: float = BOOT_TIMEOUT, secret: Optional[str] = None) -> Dict[str, object]:
    """Start a throwaway host inside the envelope, read /proc, stop it."""
    worktree = str(p["worktree"])
    home = str(p["home"])
    agents = str(p["agents"])
    log = str(p["log"])
    port = _free_port()
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", os.path.expanduser("~")),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "DSH_HOME": home,
        "DSH_AGENTS_HOME": agents,
    }
    if secret:
        env[SECRET_ENV] = secret
    if os.environ.get("DSH_PERMISSION_MODE"):
        env["DSH_PERMISSION_MODE"] = os.environ["DSH_PERMISSION_MODE"]
    argv = ["dsh", "web"]
    for overlay in p["overlays"]:
        argv += ["--patch", str(overlay)]
    argv += ["--port", str(port), "--no-open"]

    before = _dsh_home_surface()
    with open(log, "wb") as log_fh:
        proc = subprocess.Popen(
            argv,
            cwd=worktree,
            env=env,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    result: Dict[str, object] = {
        "port": port,
        "pid": proc.pid,
        "argv": argv,
        "env_keys": sorted(env),
        "listening": False,
        "injected": bool(secret),
        "boot_seconds": None,
        "environ": {},
        "cwd": None,
        "cmdline": None,
        "home_before": before,
        "home_after": None,
        "stopped": False,
        "log_tail": "",
    }
    started = time.time()
    try:
        while time.time() - started < timeout:
            if proc.poll() is not None:
                break
            if _port_open(port):
                result["listening"] = True
                result["boot_seconds"] = round(time.time() - started, 2)
                break
            time.sleep(0.2)
        if result["listening"]:
            # Boot diagnostics (plugin import failures) land *after* the port opens.
            time.sleep(SETTLE_SECONDS)
            result["environ"] = _read_environ(proc.pid)
            result["cwd"] = _read_link(proc.pid, "cwd")
            try:
                with open("/proc/%d/cmdline" % proc.pid, "rb") as fh:
                    result["cmdline"] = [x.decode("utf-8", "replace") for x in fh.read().split(b"\0") if x]
            except OSError:
                result["cmdline"] = None
    finally:
        result["stopped"] = _stop(proc)
        result["home_after"] = _dsh_home_surface()
        try:
            with open(log, "r", encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
            result["log_tail"] = _redact("".join(lines[-8:]))
            result["log_text"] = _redact("".join(lines[-200:]))
        except OSError:
            pass
    return result


def _stop(proc: subprocess.Popen) -> bool:
    if proc.poll() is not None:
        return True
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except OSError:
        try:
            proc.terminate()
        except OSError:
            return False
    deadline = time.time() + STOP_TIMEOUT
    while time.time() < deadline:
        if proc.poll() is not None:
            return True
        time.sleep(0.1)
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except OSError:
        try:
            proc.kill()
        except OSError:
            return False
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        return False
    return True


_BOOT_MARKERS = ("did not activate", "failed to import", "ERR_MODULE_NOT_FOUND")
# A row that failed to mount, or the host itself failing to start, shows up as a
# traceback or as an *Error / *Exception line in the boot log.
_BOOT_ERROR_RE = re.compile(
    r"Traceback \(most recent call last\)"
    r"|\b[A-Za-z_][A-Za-z0-9_]*(?:Error|Exception)\b"
    r"|\b(?:Error|Exception)\b"
)


def boot_errors(log_text: str) -> List[str]:
    """Lines that prove a mounted entry (or the probe host) did not start cleanly."""
    out: List[str] = []
    for line in (log_text or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if any(marker in stripped for marker in _BOOT_MARKERS) or _BOOT_ERROR_RE.search(stripped):
            out.append(stripped)
    return out


def _row(axis: str, status: str, carrier: str, observed: str, expected: str, strength: str, excludes: str) -> Dict[str, str]:
    return {
        "axis": axis,
        "status": status,
        "carrier": carrier,
        "observed": observed,
        "expected": expected,
        "strength": strength,
        "excludes": excludes,
    }


def evidence(p: Dict[str, object], r: Dict[str, object]) -> List[Dict[str, str]]:
    """One row per axis, each stating what it observed and what it excludes.

    `boot` and `config-surface` are cross-cutting and always reported; every
    other row disappears when its axis is not requested — an evidence table that
    stays green after an axis is removed would be printing, not checking.
    """
    wanted = set(p.get("axes") or AXES)
    home = str(p["home"])
    agents = str(p["agents"])
    worktree = str(p["worktree"])
    env = r.get("environ") or {}
    rows: List[Dict[str, str]] = []

    def add(axis: str, status: str, carrier: str, observed: str, expected: str, strength: str, excludes: str) -> None:
        if axis in ("boot", "config-surface") or axis in wanted:
            rows.append(_row(axis, status, carrier, observed, expected, strength, excludes))

    def effect(axis: str, carrier: str, key: str, want: str, excludes: str) -> None:
        got = env.get(key, "")
        add(axis, "pass" if got == want else "fail", carrier,
            "%s=%s" % (key, got or "<unset>"), "%s=%s" % (key, want), "effect", excludes)

    add("dsh-home", "pass" if env.get("DSH_HOME") == home else "fail",
        "environ DSH_HOME", "DSH_HOME=%s" % (env.get("DSH_HOME") or "<unset>"),
        "DSH_HOME=%s" % home, "effect", "the host reading config from the shared home")
    shared_agents_root = os.environ.get("_WKTREE_REAL_AGENTS_HOME") or os.path.join(
        os.path.expanduser("~"), ".agents"
    )
    shared_agents_md = os.path.join(shared_agents_root, "AGENTS.md")
    private_agents_md = os.path.join(agents, "AGENTS.md")
    add("agents",
        "pass" if env.get("DSH_AGENTS_HOME") == agents else "fail",
        "environ DSH_AGENTS_HOME",
        "DSH_AGENTS_HOME=%s; private AGENTS.md=%s; shared %s=%s"
        % (
            env.get("DSH_AGENTS_HOME") or "<unset>",
            "present" if os.path.exists(private_agents_md) else "absent",
            shared_agents_md,
            "present" if os.path.exists(shared_agents_md) else "absent",
        ),
        "DSH_AGENTS_HOME=%s" % agents,
        "effect",
        "a shared agents root contributing AGENTS.md/skills")

    real_home = os.environ.get("_WKTREE_REAL_DSH_HOME") or os.path.join(os.path.expanduser("~"), ".dsh")
    shared_patch = os.path.join(real_home, "cordis.patch.yml")
    no_home_patch = not os.path.exists(os.path.join(home, "cordis.patch.yml"))
    argv = list(r.get("argv") or [])
    patches = [argv[i + 1] for i, item in enumerate(argv[:-1]) if item == "--patch"]
    add("mcp", "pass" if no_home_patch else "fail", "private home + --patch argv",
        "home has no cordis.patch.yml; patches=%d %s" % (len(patches), patches or ""),
        "home-level MCP rows are not loaded; only this worktree's overlays are",
        "carrier", "the shared home patch (%s) injecting its rows" % shared_patch)

    log_text = str(r.get("log_text") or "")
    boot = boot_errors(log_text)
    listening = bool(r.get("listening"))
    boot_seconds = r.get("boot_seconds")
    host_started = listening and boot_seconds is not None
    hooks_mentions = [line for line in boot if "hooks" in line.lower()]
    hooks_json = p.get("hooks_json")
    if hooks_json and hooks_mentions:
        add("hooks", "fail", "overlay hooks row",
            "overlay exists but the entry did not activate: %s" % hooks_mentions[0][:160],
            "the hooks config of this worktree is the one loaded", "carrier",
            "a hooks row that silently failed to mount")
    elif hooks_json:
        ref = any(str(hooks_json) in _read_text(o) for o in p["overlays"])
        if ref:
            add("hooks", "pass", "overlay hooks row",
                "hooks.json=%s; referenced by an overlay" % hooks_json,
                "the hooks config of this worktree is the one loaded", "carrier",
                "hook rows inherited from another tree")
        else:
            add("hooks", "skip", "-",
                "hooks.json exists but no project overlay mounts it: %s" % hooks_json,
                "nothing was required here", "carrier",
                "hook rows inherited from another tree (none are loaded)")
    else:
        add("hooks", "skip", "-", "no .dsh/hooks.json in this worktree", "-", "carrier",
            "nothing to isolate")

    cwd = r.get("cwd")
    mode = env.get("DSH_PERMISSION_MODE") or "workspace-write (unset)"
    claims = _workspace_root_claims(p["overlays"])
    add("sandbox", "pass" if cwd and os.path.realpath(str(cwd)) == worktree else "fail",
        "session cwd + permission mode",
        "host cwd=%s; DSH_PERMISSION_MODE=%s%s"
        % (cwd, mode, "; overlay declares workspaceRoot: " + claims[0] if claims else ""),
        "cwd=%s; the shipped policy derives workspaceRoot from process.cwd(), so the root is this worktree"
        % worktree,
        "effect",
        "the host starting in a different directory; an overlay that overrides workspaceRoot is "
        "reported above, not judged")

    creds = _credential_scan(home)
    injected = bool(r.get("injected"))
    leaked = sorted(
        k for k in env if k.endswith("_API_KEY") and not (injected and k == SECRET_ENV)
    )
    with_material = [c for c in creds if c["material"]]
    add("credentials", "pass" if not with_material and not leaked else "fail",
        "private home (recursive)",
        "files=%s; model-credential material=%s; unexpected *_API_KEY in env=%s"
        % (["%s(%dB)" % (c["file"], c["size"]) for c in creds] or "none",
           [c["file"] for c in with_material] or "none", leaked or "none"),
        "no model credential reaches this envelope; the host's own browser-session grant is not one",
        "carrier", "the shared home's credential store (llm-*, .credentials.yaml with a model key)")

    if not host_started:
        boot_status = "fail"
        boot_observed = "host did not start (listening=%s, boot_seconds=%s)" % (
            listening, boot_seconds)
        if boot:
            boot_observed += "; log: %s" % boot[0][:160]
    elif boot:
        boot_status = "fail"
        boot_observed = "%d failed entr%s: %s" % (
            len(boot), "y" if len(boot) == 1 else "ies", boot[0][:160])
    else:
        boot_status = "pass"
        boot_observed = "0 failed entries"
    add("boot", boot_status, "probe boot log", boot_observed,
        "the probe host started and every mounted row activated "
        "(a row that fails to import changes behaviour silently)",
        "effect",
        "an overlay row that silently did not mount, or the probe host never starting")

    before = r.get("home_before") or {}
    after = r.get("home_after") or {}
    changed = sorted(
        {k for k in before if before.get(k) != after.get(k)}
        | {k for k in after if k not in before}
        | {k for k in before if k not in after}
    )
    add("config-surface", "pass" if not changed else "fail", "~/.dsh (recursive)",
        "changed keys=%s" % (changed[:5] or "none"),
        "no write to the shared home outside the excluded runtime dirs",
        "carrier",
        "a write to the config surface (top-level files + %s); everything else in the home is "
        "written by the live host, so it is not judged" % " + ".join(_CFG_DIRS))
    return rows


def _credential_scan(home: str) -> List[Dict[str, object]]:
    """Files in the private home that look like credential storage, with a material flag."""
    hits: List[Dict[str, object]] = []
    for root, _dirs, files in os.walk(home):
        for name in files:
            path = os.path.join(root, name)
            rel = os.path.relpath(path, home)
            lowered = rel.lower()
            if not (
                ".credentials" in lowered
                or "llm-" in lowered
                or "credential" in lowered
                or lowered.endswith(("auth.json", "auth.yaml", "secrets.yaml", "secrets.json"))
            ):
                continue
            try:
                size = os.path.getsize(path)
            except OSError:
                size = -1
            text = _read_text(path)[:8192]
            material = any(tok in text for tok in ("sk-", "apiKey", "api_key", "deepseek", "openai", "anthropic", "AZURE_OPENAI"))
            hits.append({"file": rel, "size": size, "material": material})
    return hits


_TOKEN_RE = re.compile(r"token=[A-Za-z0-9_\-]+")


def _starttime(pid: int) -> Optional[str]:
    """Field 22 of /proc/<pid>/stat: the identity that survives exec."""
    try:
        with open("/proc/%d/stat" % pid, "rb") as fh:
            data = fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    end = data.rfind(")")
    if end == -1:
        return None
    fields = data[end + 2:].split()
    return fields[19] if len(fields) > 19 else None


def _alive(pid: int) -> bool:
    """True only if the process exists and is not a zombie."""
    try:
        with open("/proc/%d/stat" % pid, "rb") as fh:
            data = fh.read().decode("utf-8", "replace")
    except OSError:
        return False
    end = data.rfind(")")
    if end == -1:
        return True
    fields = data[end + 2:].split()
    return not (fields and fields[0] == "Z")


def _redact(text: str) -> str:
    """Keep tokens out of stored evidence; probe.log keeps the raw copy."""
    return _TOKEN_RE.sub("token=<redacted>", text)


def _workspace_root_claims(overlays: List[str]) -> List[str]:
    """Overlay lines that override the sandbox root (reported, not judged)."""
    out: List[str] = []
    for path in overlays:
        for line in _read_text(str(path)).splitlines():
            if "workspaceRoot" in line and not line.strip().startswith("#"):
                out.append("%s: %s" % (os.path.basename(str(path)), line.strip()))
    return out


def _read_text(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def _listdir(path: str) -> List[str]:
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def _hint(rows: List[Dict[str, str]]) -> str:
    failed = {row["axis"] for row in rows if row["status"] == "fail"}
    if not failed:
        return ""
    if "credential-residue" in failed:
        return "the secret is still on disk somewhere; do not reuse it. Inspect the residue paths in the failed row."
    if "credential-pairing" in failed:
        return "an entry has no matching exit; the gate is open. Run `wktree minus` and revoke the key."
    if "boot" in failed or "hooks" in failed:
        return (
            "an overlay row did not mount: the plugin it names is probably not installed in this "
            "DSH. Install it into the envelope home (DSH_HOME=<envelope>/dsh-home dsh plugin "
            "--profile web add <package>) or drop that row, then rerun `wktree plus`."
        )
    return "see the failed axis rows; the envelope is not proven."


def plus(
    worktree: Optional[str] = None,
    axes: Optional[List[str]] = None,
    secret: Optional[str] = None,
    secret_env: Optional[str] = None,
) -> Dict[str, object]:
    wt = worktree_root(worktree)
    p = prepare(wt, axes, credential_env=SECRET_ENV if secret else None)
    entered = None
    started_at = time.time()
    if secret:
        entered = credential_enter(str(p["state_dir"]), secret, source_env=secret_env)
    try:
        r = probe(p, secret=secret)
    finally:
        pass
    rows = evidence(p, r)
    credential = None
    if secret:
        exited = credential_exit(
            str(p["state_dir"]),
            secret,
            roots=[str(p["state_dir"]), wt],
            window_roots=[tempfile.gettempdir()],
            since=started_at - 5,
        )
        fp = fingerprint(secret)
        injected = (r.get("environ") or {}).get(SECRET_ENV) == secret
        credential = {
            "fingerprint": fp,
            "source_env": entered["source_env"],
            "injected_env": entered["injected_env"],
            "ttl_hours": entered["ttl_hours"],
            "model": entered["model"],
            "enter_file": entered["file"],
            "exit_file": exited["file"],
            "paired": exited["paired_with_entry"],
            "residue": exited["residue"],
        }
        if "credentials" in set(p["axes"]):
            rows.append(
                _row(
                    "credential-injection",
                    "pass" if injected else "fail",
                    "host environ",
                    "DEEPSEEK_API_KEY present in the host's environ=%s; fingerprint=%s" % (injected, fp),
                    "the key reached exactly one process (the probe host), by environ only",
                    "effect",
                    "the key being read from a file, or never reaching the host",
                )
            )
            rows.append(
                _row(
                    "credential-residue",
                    "pass" if not exited["residue"] else "fail",
                    "filesystem sweep",
                    "%d file(s) contain the secret%s"
                    % (len(exited["residue"]), ": " + exited["residue"][0] if exited["residue"] else ""),
                    "no plaintext in the state dir or worktree (full scan), and none in /tmp files "
                    "touched during this run",
                    "effect",
                    "the secret surviving in the state dir, the worktree, or a /tmp file written during the gate",
                )
            )
            rows.append(
                _row(
                    "credential-pairing",
                    "pass" if exited["paired_with_entry"] else "fail",
                    "enter/exit records",
                    "exit record paired with an entry for fingerprint %s=%s" % (fp, exited["paired_with_entry"]),
                    "every entry has exactly one exit, same fingerprint",
                    "carrier",
                    "an entry without an exit (an open gate)",
                )
            )
    ok = all(row["status"] != "fail" for row in rows)
    report = {
        "schema": SCHEMA_PLUS,
        "worktree": wt,
        "state_dir": p["state_dir"],
        "home": p["home"],
        "agents": p["agents"],
        "launch": p["launch_file"],
        "listening": r["listening"],
        "boot_seconds": r["boot_seconds"],
        "stopped": r["stopped"],
        "contract": {
            "schema": SCHEMA_PLUS,
            "axes": list(p["axes"]),
            "strength": {
                "effect": "read back from the running process (/proc)",
                "carrier": "read from what the host was started with (env, argv, files)",
            },
            "generated_by": "wktree 0.1.0",
            "generated_at": _iso(),
        },
        "probe": {
            "command": r.get("argv"),
            "env_names": r.get("env_keys"),
            "port": r.get("port"),
            "boot_seconds": r.get("boot_seconds"),
            "stopped": r.get("stopped"),
        },
        "rows": rows,
        "ok": ok,
        "credential": credential,
        "boot_errors": boot_errors(str(r.get("log_text") or "")),
        "hint": _hint(rows),
        "log_tail": r["log_tail"],
    }
    with open(os.path.join(str(p["state_dir"]), "evidence.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, sort_keys=True)
    with open(os.path.join(str(p["state_dir"]), "evidence.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": _iso(), "ok": ok, "rows": rows}, ensure_ascii=False) + "\n")
    return report


def minus(worktree: Optional[str] = None) -> Dict[str, object]:
    wt = worktree_root(worktree)
    st = state_dir(wt)
    killed = False
    pid_file = os.path.join(st, "host.pid")
    stale = False
    pid = 0
    if os.path.isfile(pid_file):
        parts = _read_text(pid_file).split()
        try:
            pid = int(parts[0]) if parts else 0
        except ValueError:
            pid = 0
        want_start = parts[1] if len(parts) > 1 else None
        if pid > 0 and want_start and _starttime(pid) not in (None, want_start):
            stale = True
            pid = 0
        if pid > 0:
            try:
                os.kill(pid, 0)
            except OSError:
                pid = 0
            if pid:
                # Only signal the group when the recorded pid *is* its leader;
                # otherwise a launch.sh-started host shares the caller's group
                # and killpg would take the caller down with it.
                try:
                    pgid = os.getpgid(pid)
                except OSError:
                    pgid = None
                try:
                    if pgid == pid:
                        os.killpg(pgid, signal.SIGTERM)
                    else:
                        os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
                deadline = time.time() + 3.0
                while time.time() < deadline and _alive(pid):
                    time.sleep(0.1)
                if _alive(pid):
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except OSError:
                        pass
                    deadline = time.time() + 2.0
                    while time.time() < deadline and _alive(pid):
                        time.sleep(0.1)
                killed = not _alive(pid)
    existed = os.path.isdir(st)
    if existed:
        shutil.rmtree(st)
    still_alive = False
    if pid > 0 and _alive(pid) and not killed:
        still_alive = True
    if still_alive:
        # Keep the envelope: deleting a state dir a live host still uses would
        # leave the operator with a running host and no evidence of it.
        return {
            "schema": "wktree.minus@1",
            "worktree": wt,
            "state_dir": st,
            "existed": existed,
            "removed": False,
            "killed": False,
            "alive": True,
            "stale": stale,
            "error": "the recorded host is still running after SIGTERM/SIGKILL; state kept",
        }
    return {
        "schema": "wktree.minus@1",
        "worktree": wt,
        "state_dir": st,
        "existed": existed,
        "removed": not os.path.exists(st),
        "killed": killed,
        "stale": stale,
    }
