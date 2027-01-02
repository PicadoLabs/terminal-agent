# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- `AGENTS.md` with guidelines for contributors and coding agents (#25).
- PyPI downloads badge in the README.
- Ruff configuration in `pyproject.toml` and dev install/test/lint docs in the README (#26).

### Changed

- Default model names now come from one `DEFAULT_MODELS` mapping and use current models (#19).

### Fixed

- Configured `asyncio_default_fixture_loop_scope = "function"` and bumped `pytest-asyncio` minimum to `0.24.0` (#26).
- Improved benchmark workspace cleanup for read-only Git objects on Windows, with a regression test (#15).

## [0.1.1] - 2026-10-29

### Changed

- Changed the license from MIT to Apache 2.0.
- `--version` now reads the version from the package's `__version__`.
- Updated the contributing guide and the issue and pull request templates.
- Documented the `clean` command and corrected the first-task command in the README.

## [0.1.0] - 2026-09-11

### Added

- First PyPI release, published as `terminal-agent-cli`.
- Core agent loop with independent verification, checkpoints and sandboxed execution.
- `clean` command to prune old sessions and checkpoints (#7).
- `--version` flag (#8).

[Unreleased]: https://github.com/PicadoLabs/terminal-agent/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/PicadoLabs/terminal-agent/releases/tag/v0.1.1
[0.1.0]: https://pypi.org/project/terminal-agent-cli/0.1.0/
