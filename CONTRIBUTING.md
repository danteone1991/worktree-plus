# Contributing

Thanks for looking at worktree-plus. This is a small, pure-standard-library
Python CLI; the whole surface is `wktree` and the six verbs
`create` / `remove` / `list` / `plus` / `minus` / `install`.

## Development environment

| Requirement | Notes |
|---|---|
| Python ≥ 3.9 | tests run on 3.9–3.15 in CI |
| git ≥ 2.17 | `git worktree` support |
| Linux + `/proc` | required to exercise `plus`/`minus` (they fail with exit 69 elsewhere, by design) |
| DSH on `PATH` | only for the real-host integration test (`0.2.2-rc.1` tested; earlier versions untested) |

The package uses the `src/` layout. Tests bootstrap `src/` on `sys.path`
themselves, so a source checkout needs no editable install:

```bash
python3 -m unittest discover -s tests -p 'test_*.py'
```

If you prefer an installed package: `python3 -m venv .venv && .venv/bin/pip install -e .`
then run the same command.

## Real-host integration test

It starts one real `dsh web --no-open` host, uses a free port in **18400–18599**,
reads `/proc`, stops the host and removes its state directory:

```bash
WKTREE_INTEGRATION=1 python3 -m unittest tests.integration.test_envelope_real -v
```

It is skipped unless `WKTREE_INTEGRATION=1` and `dsh` is on `PATH`. Never bind a
port outside 18400–18599, and never run `dsh web` without `--no-open` in tests.

## Build and self-check

```bash
python3 -m venv /tmp/build-venv
/tmp/build-venv/bin/pip install build twine
/tmp/build-venv/bin/python -m build
/tmp/build-venv/bin/twine check --strict dist/*
```

Building from source needs `setuptools>=77` (the PEP 639 SPDX `license`
metadata); offline or old build backends can install the published wheel
instead. The sdist carries `docs/`, `LICENSE`, the changelog and the tests; the
wheel carries the package plus the bundled
`templates/skills/wktree-manager/SKILL.md`.

## Pull requests

1. Keep `create/list/remove` free of configuration writes: a plain worktree must
   stay indistinguishable from one made by hand.
2. Never write `~/.dsh`. State belongs under
   `${XDG_STATE_HOME:-~/.local/state}/wktree/`, project state under
   `<project>/.dsh/`, git metadata under `.git/worktrees/`.
3. Evidence must stay honest: a failing `plus` row or a failed command is a
   failure. Do not soften `fail` into `pass`/`skip` in code, tests, docs or PR
   descriptions.
4. Add a test for every behaviour change; keep the suite green on 3.9–3.15.
5. Do not commit build artifacts (`dist/`, `build/`, `*.egg-info/`) or secrets.

## Project URLs

`[project.urls]` is intentionally absent until the project has a public
repository page; add it in the first release that publishes one.

## Releasing (not done yet)

The first PyPI release is prepared but deliberately **not performed** by this
repository's automation.

- `worktree-plus` was available on PyPI as of 2026-12-04. That is a snapshot, not
  a reservation: a Trusted Publishing *pending publisher* does not reserve the
  name, so create it and upload 0.1.0 in the same window.
- Use Trusted Publishing (OIDC): a dedicated release workflow with
  `permissions: id-token: write` and `environment: pypi`, built from the same
  commit as the tag. No long-lived API token.
- Before the first upload, fill the repository **description** and **topics**
  (`git-worktree`, `isolation`, `ai-agents`, `python-cli`, `linux`) and add
  `[project.urls]` (repository, issues, changelog).
- `ci.yml` only tests; it never publishes.
