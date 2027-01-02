# AGENTS.md

Guidelines for AI coding agents and human contributors working on **Terminal Agent** (`terminal-agent-cli`).

## Project Overview

Terminal Agent is a verify-first autonomous terminal coding agent maintained by **PicadoLabs**.
It follows a closed-loop workflow: `OBSERVE -> PLAN -> ACT -> TEST -> INDEPENDENT VERIFY -> REPAIR -> PROVE COMPLETION`.

## Repository Layout

- `src/terminal_agent/` — Main Python package (`hatchling` src-layout)
  - `agent/` — Bounded autonomous loop orchestrator (`loop.py`)
  - `checkpoints/` — File snapshot and rollback manager (`manager.py`)
  - `cli/` — Typer CLI entrypoint (`main.py`), Rich UI (`ui.py`, `theme.py`), and subcommands (`cli/commands/`)
  - `config/` — Pydantic configuration schema and settings (`schema.py`, `settings.py`)
  - `context/` — BM25 deterministic ranker and repository context engine
  - `git/` — Git adapter and working branch helpers
  - `planner/` — Task contract generator and planner
  - `providers/` — LLM provider adapters (`ollama`, `openai`, `anthropic`, `gemini`, `mock`), detector, and factory
  - `recovery/` — Failure classifier and recovery strategies
  - `sandbox/` — Execution sandboxes (`local.py`, `docker.py`, `base.py`)
  - `security/` — Command classifier, policy enforcer, and `SecretGuard`
  - `session/` — SQLite and JSON session persistence
  - `telemetry/` — Event logging and metrics
  - `tools/` — File, command, git, and checkpoint tools plus registry
  - `verifier/` — Independent test runners, assertions, and verification engine
- `tests/` — Pytest suite (`e2e/`, `integration/`, `unit/`, `validation/`)
- `benchmarks/` — SWE evaluation harness (`runner.py`) and 10 benchmark tasks (`tasks/`)
- `.github/` — Issue/PR templates and CI workflow (`workflows/ci.yml`)

## Setup and Verification Commands

Install locally for development (Python `>=3.10`, Git `2.30+`):

```bash
pip install -e .[dev]
```

Optional Docker sandbox dependency:

```bash
pip install -e .[docker]
```

Run tests:

```bash
# Collect tests without executing
pytest --collect-only -q

# Full test suite (57 tests currently collected)
pytest tests/ -v

# Single test file
pytest tests/unit/test_benchmarks.py -v
```

Run the benchmark harness:

```bash
python -m benchmarks.runner
```

Build and validate distribution artifacts:

```bash
python -m build
python -m twine check dist/*
```

## Working Conventions

- **Minimal diffs:** Only change what is necessary for the task. Avoid unrelated refactors or formatting churn.
- **Conventional Commits:** Prefix commit messages with `feat`, `fix`, `docs`, `chore`, `refactor`, or `test`, optionally scoped (e.g., `docs(repo): add AGENTS.md`).
- **Keep docs and tests in sync:** Update `README.md` or unit tests whenever CLI commands, config schemas, or public behavior change.
- **No fake claims:** Report only the exact commands and tests you actually ran and their real exit status/output. Explicitly note skipped tests (such as Docker tests when no daemon is available).
- **Windows compatibility:** Keep path handling, process cleanup, and git workspace removal cross-platform (see `safe_rmtree` in `benchmarks/runner.py`).

## Security Boundaries

- Never commit API keys, tokens, `.env`, `*.pem`, `*.key`, or credentials.
- Respect `SecretGuard` and the command classification policy (`SAFE`, `WRITE`, `DESTRUCTIVE`, `NETWORK`, `PRIVILEGED`).
- Do not weaken sandbox isolation or bypass verification checks to make a task appear passing.

## Pull Request Checklist

- [ ] Branch created from up-to-date `main`.
- [ ] Changes are scoped to a single issue or fix.
- [ ] Relevant tests were added/updated and executed locally.
- [ ] No secrets, debug artifacts, or temporary files are staged.
- [ ] PR description states what changed, why, and how it was verified (e.g., `Closes #<issue>`).
