---
name: wktree-manager
description: "Create git worktrees and carry the isolation envelope into them: /wktree-manager --create | --remove | --list | --plus | --minus. USE WHEN the human types /wktree-manager, or asks for a new worktree / a branch worktree, or asks to isolate MCP, hooks, credentials, DSH_HOME, the sandbox root, or a user-level AGENTS.md inside one worktree. NOT FOR editing files, NOT FOR reading the repo, NOT FOR merging branches."
whenToUse: "When the human says /wktree-manager, or asks for a new worktree, or asks for isolation that native git worktree does not provide."
user-invocable: true
---

# wktree-manager

## Where to run it

| Verb | cwd must be |
|---|---|
| `--create` | **the repo you want a worktree of** (the official tool reads the session's repo; the CLI reads the cwd's repo) |
| `--plus` / `--minus` / `--remove` / `--list` | the worktree itself, or pass `--path <worktree>` |

`--path` has no meaning for the official `create_worktree` tool (it takes only
`name` / `from`); if the human asks for `--create --path`, use the CLI path.

## Commands

| Human types | What you run | Then |
|---|---|---|
| `--create [<branch>] [--from <base>] [--path <dir>]` | **official tool first**: `create_worktree({name?, from?})`; else `{{WKTREE_CMD}} create --json …` | the official tool switches cwd itself; with the CLI, switch via `working_directory` to the returned `path` |
| `--remove <path\|branch> [--force]` | `{{WKTREE_CMD}} remove --json …` | report; nothing to switch |
| `--list` | `{{WKTREE_CMD}} list --json` | report the table |
| `--plus [--axes …]` | `{{WKTREE_CMD}} plus --json` | report every row; if `ok=false`, quote the failed rows and the `hint` — never call it a success |
| `--minus [--path <dir>]` | `{{WKTREE_CMD}} minus --json` | report what was removed |

## What "done" means

### create

1. **Before** creating, record the baseline: `git -C <repo> status --porcelain`.
2. Create (official tool, or CLI when the tool is not in the catalog).
3. Verify, and report each check:
   - the returned `path` is a directory;
   - `git -C <path> rev-parse --abbrev-ref HEAD` equals the branch;
   - the repo's `git status --porcelain` equals the baseline.
4. Report `path` / `branch` / base commit (**the official tool names it
   `baseCommit`; the CLI names it `base_sha`**) and which path you took
   (`official tool` or `CLI fallback`).

Do **not** fall back to the CLI if the official tool *runs and fails* (duplicate
branch, bad name): report its error. Fallback is only for "tool not in the
catalog".

Side effect to mention when it happens: the official tool keeps checkouts in
`<repo>/.agents/worktrees/<name>` and writes `<repo>/.agents/worktrees/.gitignore`
containing `*` on first use. That pool is ignored by git, not "a configuration
write"; the CLI instead puts checkouts beside the repo (`<repo>-<branch>`).

### plus

Success = `ok: true` **and** no row with `status: "fail"`. A `skip` row means
that axis is not configured in this worktree (e.g. no hooks row in its `.dsh/`);
it is acceptable **only** when reported as skipped, never as passed. `--axes`
decides which evidence rows are produced; it does not edit the project's overlays.

Read the returned rows, not the human table:

| field | meaning |
|---|---|
| `status` | `pass` / `skip` / `fail` |
| `strength` | `effect` = read back from the running process (`/proc`); `carrier` = read from what it was started with (env, argv, files). A `carrier` row does not prove runtime behaviour |
| `observed` / `expected` | what was read vs what was required |
| `excludes` | which failure this check rules out — the column that says what the evidence is worth |

Top-level fields: `listening` (the throwaway host bound its port), `boot_seconds`,
`stopped` (the host was stopped), `boot_errors` (rows that failed to mount),
`launch` (how to start a real session inside this envelope), `credential`
(`null` = the two-way credential gate did not run).

After `plus`, independently confirm the throwaway host is gone before saying
"done": `ss -ltn | grep -E ':184[0-9][0-9]|:185[0-9][0-9]'` shows nothing and
`stopped` is true.

### minus

Removes the envelope only: first it stops the host recorded in
`<state>/host.pid` (that is what `launch.sh` writes), then the state directory
(private `DSH_HOME`, agents root, evidence, credential records). It does **not** delete
the worktree or its branch — that is `--remove`. `killed: true` means a running host was stopped; `killed: false` means none was
recorded or it had already exited (not a failure). `stale: true` means the pid in
`host.pid` no longer belongs to that host (it was not killed). If a host survives
SIGTERM/SIGKILL the envelope is **kept** and `alive: true` is returned — report
that as a failure, not a success. Success = `removed: true`.

## Rules

1. **Always pass `--json`** and read the returned fields; never parse the
   human-readable table.
2. On a non-zero exit print the exit code and `stderr` verbatim: `64` usage (bad
   branch name / target exists / main worktree), `69` not inside a git work tree,
   `1` git refused or a `plus` row failed. (These are CLI codes; the official tool
   has no exit code — its error text is the report.)
3. Never invent a path, never `rm -rf`, never remove the main worktree.
4. Never write `~/.dsh` or any DSH configuration. `--plus` is the only command
   that writes state, and it writes under its own state directory
   (`${XDG_STATE_HOME:-~/.local/state}/wktree/…`); its `config-surface` row
   compares `~/.dsh` before and after to prove it.
5. `--plus` is honest about failure. A row can be `pass`, `skip`, or `fail`;
   `boot` fails when an overlay row did not activate (usually the plugin is not
   installed in the envelope home). Report it as a failure; never soften it.
6. If the human gives no branch, the CLI picks `wt-<timestamp>`; the official tool
   picks `dsh-<session prefix>-<rand>`. Report the name that was picked instead of
   choosing one yourself.

## Known limitation (say it, do not paper over it)

1. A DSH session's workspace bucket is fixed at the session's **birth cwd**.
   Switching cwd with `working_directory` does not change the bucket. A session that
   needs its own bucket must be opened at the new path.

2. Under `workspace-write` on Linux, each bash command inside the envelope runs in its
   own bubblewrap namespace with a **private tmpfs on `/tmp`**: `touch /tmp/x` returns
   exit 0 and is visible inside that same command, but it is gone for the next command
   and never appears on the real filesystem. This is **not** a silent denial — `/tmp` is
   inside the mode's writable grant, and a genuinely off-grant write (e.g. `~`, `/usr`)
   fails loudly (exit 1, read-only filesystem). The behaviour depends on the runner (the
   Landlock rung persists `/tmp` writes), so do not generalise it. To know whether a
   write landed, look at the filesystem — never at the exit code.
