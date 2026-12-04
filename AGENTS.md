# AGENTS.md — repo rules for AI agents

- Read `README.md` and `docs/wktree.md` before changing behaviour.
- `create`/`list`/`remove` must never write configuration; `plus`/`minus` are the only verbs that write state.
- Tests: `python3 -m unittest discover -s tests -p 'test_*.py'` (must stay green on 3.9–3.15).
- Real host test: `WKTREE_INTEGRATION=1 python3 -m unittest tests.integration.test_envelope_real -v`; ports only 18400–18599; `dsh web` always `--no-open`.
- Never write `~/.dsh`; envelope state goes under `${XDG_STATE_HOME:-~/.local/state}/wktree/`.
- Never store credentials; keys only pass through the environment for one probe host.
- Do not soften evidence: a `fail` row or a failed command is a failure, never `pass`/`skip`.
- Do not commit `dist/`, `build/`, `*.egg-info/`, or any secret.
- Keep the public tree free of internal notes: no ticket numbers, no personal paths, no non-public URLs.
