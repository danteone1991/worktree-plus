# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-12-04

### Added

- `wktree create` / `remove` / `list`: native `git worktree` semantics, with no
  configuration writes; `remove` refuses the main worktree and dirty trees
  without `--force`.
- `wktree plus`: builds a per-worktree isolation envelope (private `DSH_HOME`
  and agents root, project `.dsh/*.patch.yml` overlays, sandbox root) and
  verifies it with a one-shot `dsh web` host whose kernel facts are read back
  from `/proc`.
- Six-axis evidence table with `status` / `strength` (`effect` vs `carrier`) /
  `observed` / `expected` / `excludes` per row, plus the cross-cutting `boot`
  and `config-surface` rows. JSON output via `--json`.
- `wktree minus`: stops the host recorded in the envelope (pid + process start
  time) and removes the state directory; a host that cannot be stopped keeps
  the envelope and reports `alive: true`.
- `wktree install --user|--project`: installs the `/wktree-manager` skill for
  DSH without writing `~/.dsh`.
- Linux `/proc` platform gate: `plus`/`minus` fail with exit code `69` when the
  platform is not Linux or `/proc/self/stat` is missing; the plain git verbs
  keep working everywhere.
- `python -m worktree_plus` entry point, equivalent to the `wktree` script.
- MIT license.
