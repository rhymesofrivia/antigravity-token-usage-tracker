# Changelog

All notable changes to this project are documented in this file.

## [1.2.0] - 2026-11-30

### Added
- **Per-Model Breakdown (`--by-model`):** Aggregates conversation counts, turns, `input_tokens`, `output_tokens`, `cache_read_tokens`, `new_tokens`, and `total_context_tokens` by model in both human-readable tables (`--by-model`) and JSON output (`all_time.by_model`). Legacy logs without a `model` field are grouped under `unspecified`.
- **Automated Release Workflow:** Added `.github/workflows/release.yml` to validate version tags and publish GitHub Releases automatically on `v*` tags.

### Changed
- **Faster Cold-Cache Scans:** `discover_transcripts` now prefers compact `transcript.jsonl` when non-empty and falls back to `transcript_full.jsonl`, reducing initial disk reads without changing token counts.
- **Cache Schema (`CACHE_VERSION = 2`):** Automatically invalidates and rebuilds older `version: 1` cache files so `by_model` stats populate cleanly.
- **Portable Skill Instructions:** Updated `skills/token-usage/SKILL.md` to reference `../../scripts/usage_report.py` relative to the skill directory alongside default global paths.

### Fixed
- **Windows Store Python Stub Bypass:** `bin/agy-tokens.cmd` now verifies `python` and `py -3` actually execute Python 3.8+ instead of trusting `where python` (which can match the Microsoft Store alias stub). `bin/agy-tokens` likewise checks for Python 3.8+.
- **Python 3.8–3.10 ISO Timestamp Compatibility:** Normalized `Z`/`z` suffixes and variable-length fractional seconds (1–9 digits) before `datetime.fromisoformat()`, and guarded `astimezone()` for `<= 1970` epoch placeholders on Windows.
- **CI Matrix Coverage:** Added Python `3.9` to `.github/workflows/ci.yml` alongside `3.10` and `3.12`, plus version parity checks between `plugin.json` and `usage_report.py`.

## [1.1.0] - 2026-11-29

### Added
- Initial cross-platform release of the Antigravity Token Usage Tracker plugin, `agy-tokens` CLI, incremental `(mtime_ns, size)` cache, `--quota` integration, installers (`install.sh` / `install.ps1`), uninstallers, and GitHub Actions CI.
