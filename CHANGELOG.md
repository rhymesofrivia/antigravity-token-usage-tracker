# Changelog

All notable changes to this project are documented in this file.

## [1.3.0] - 2026-11-30

### Added
- **Live Quota Pace, Safe Budget & ETA (`--quota`):** Calculates consumption pace (`%/day` or `%/hr`), safe remaining budget until reset, and estimated time to exhaustion (`tight` vs `on_track`, plus `warming_up` and `exhausted` states) for `5h` and `weekly` quota buckets.
- **Top Conversations (`--top-conversations [N]`):** Ranks the heaviest sessions by new tokens with surface, last date, turns, cache hit %, and dominant model.
- **Hybrid API-Equivalent Cost & Cache Savings (`--cost`, `--pricing-file`):** Estimates approximate USD API cost and prompt-caching savings from `by_model` metrics using built-in reference defaults plus optional `~/.gemini/config/plugin_data/token-usage-tracker/pricing.json` (or `--pricing-file`) overrides, listing unmatched models separately as unpriced.
- **Activity & Tool-Call Summary (`--activity`):** Reports thinking turns, total and per-turn tool calls, top 15 tools, and error rates.
- **Date Range & Export Formats (`--since`, `--until`, `--format`):** Filters all metrics by inclusive `YYYY-MM-DD` bounds and supports `text`, `json`, `csv`, and `md` (Markdown) output formats.
- **Python Packaging & README Preview:** Added `pyproject.toml` (`uvx` / `pipx` ready) and `assets/preview.svg`.

### Changed
- **Cache Schema (`CACHE_VERSION = 3`):** Stores per-day `by_model`, `thinking_turns`, `tool_calls_total`, `tools`, and `errors` so `--since`/`--until` filtering stays exact directly from cache; automatically rebuilds older `v1`/`v2` cache files.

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
