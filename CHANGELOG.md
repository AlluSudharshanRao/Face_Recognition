# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `CHANGELOG.md`, `LICENSE` (MIT), `SECURITY.md`
- `docs/glossary.md`, Diátaxis-style index in `docs/README.md`, `docs/how-to/README.md` (placeholder)
- `.github/pull_request_template.md`
- `pyproject.toml`: SPDX license metadata (`license = { text = "MIT" }`)

### Changed

- Root `README.md`: links to changelog, security, glossary

### Removed

- `CONTRIBUTING.md` and `docs/contributing.md` (personal org project; no external contributor guide)

## [0.1.0] - 2026-04-16

### Added

- `fr_core` package: `AppSettings`, `FrameIncomingMessage`, `python -m fr_core.config_check`
- `pyproject.toml`, `.env.example`, `.gitignore`
- Documentation under `docs/` (design overview, getting started, configuration, architecture, roadmap)
- Reference materials under `docs/references/` (PDF/DOCX)

<!-- After the first public release, add compare/version links at the bottom of this file. -->
