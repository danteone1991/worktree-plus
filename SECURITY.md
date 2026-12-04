# Security Policy

## Reporting a vulnerability

Please do **not** open a public issue for a security problem.

- Before the project has a public repository: report it through the private
  channel you received the build from.
- After the project is public: use GitHub Security Advisories
  ("Report a vulnerability") on the repository.

We aim to acknowledge reports within a few days. Please include the version
(`wktree --version`), the platform, and the smallest command sequence that
reproduces the problem.

## What this tool touches

`wktree` is a local CLI. Its write surface is deliberately small and can be
audited from the code:

| Command | Writes |
|---|---|
| `create` / `remove` | git's own worktree metadata (`.git/worktrees/<name>`) only |
| `list` | nothing |
| `install` | one `SKILL.md` under `<project>/.dsh/skills/` or `<agents home>/skills/` |
| `plus` | one state directory under `${XDG_STATE_HOME:-~/.local/state}/wktree/<worktree>-<branch>-<hash>/` (mode 0700) |
| `minus` | removes that state directory; never the worktree or its branch |

`~/.dsh` is never written. The `plus` evidence table includes a
`config-surface` row that compares the shared DSH home's configuration surface
(top-level files + `profiles/` + `skills/`, by mtime/size) before and after the
probe host to prove it.

## Credentials

The envelope never stores model credentials on disk.

- A model key is only read from an environment variable (default
  `DEEPSEEK_API_KEY`, override with `--credential-env NAME`) for the duration of
  one probe host.
- Enter/exit records contain a SHA-256 fingerprint and metadata only, mode 0600.
- The exit half scans the state directory and the worktree for the literal
  secret, and scans `/tmp` files modified during the run (a time window, not a
  full-disk guarantee).

## The probe host

`plus` starts a throwaway `dsh web --no-open` host on a free port in
**18400–18599**, with a private `DSH_HOME`/`DSH_AGENTS_HOME`, in the worktree.
The host is stopped (SIGTERM, then SIGKILL after a timeout) before `plus`
returns. Its startup log (`<state>/probe.log`) contains the one-shot session
token in plain text; `evidence.json` and the printed output redact it. Delete or
scrub `probe.log` before sharing a state directory.

`plus`/`minus` read `/proc` and fail with exit code 69 on non-Linux systems or
when `/proc` is not mounted; they never degrade to silently removing state
without evidence.
