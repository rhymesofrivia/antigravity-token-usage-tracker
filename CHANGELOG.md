# Changelog

All notable changes to this project are documented in this file.

## [1.5.1] - 2026-12-17

### Changed
- **CI Matrix & Packaging:** Updated `.github/workflows/ci.yml` to test Python `3.10`, `3.12`, and `3.13` with an explicit `timeout-minutes: 15`, removed EOL Python 3.9 runners, and added the Python `3.14` classifier to `pyproject.toml`.
- **Reference Pricing:** Updated built-in `claude-opus` reference rates in `DEFAULT_PRICING_PER_1M` to `$5.00` input / `$0.50` cache read / `$25.00` output per 1M tokens.

### Fixed
- **TUI Period-Switch Caching:** `run_tui` now caches the all-time heatmap dataset per surface instead of re-scanning transcripts twice on every `↑`/`↓` period switch.
- **POSIX `PgUp`/`PgDn` Read Guard:** `_read_tui_key` now verifies `select.select()` readiness before reading the trailing character of `PgUp`/`PgDn` escape sequences so incomplete sequences cannot block.
- **Markdown Cost Parity:** `format_markdown` now includes `Priced Span` and the unpriced new-token count (`unpriced_new_tokens`), matching the plain-text cost view.
- **Installer Assets:** `install.sh` and `install.ps1` now also copy `assets/preview.svg` into the plugin directory when present.

## [1.5.0] - 2026-11-30

### Added
- **Visual TUI Dashboard (`Overview`):** Upgraded the interactive TUI with a 2×3 rounded KPI card grid (`Sessions`, `Prompts / Turns`, `Total Tokens`, `Active Days` & streak, `Peak Hour`, `Favorite Model`), a 26-week cyan/blue activity heatmap calendar, horizontal share/cost/quota progress bars across `Models`, `Cost`, and `Quota` tabs, and a contextual comparison tagline.
- **`↑` / `↓` Live Period Filtering Across All Tabs:** Pressing `↓` / `↑` (or `d`) in the TUI now switches periods in exact order **`Today` → `All` → `7d` → `14d` → `30d`** and filters every tab (`Overview`, `Models`, `Cost`, `Top`, `Activity`) while keeping the exact `Span: YYYY-MM-DD -> YYYY-MM-DD` visible in the header.
- **Cost Span & Unpriced Token Visibility:** `estimate_costs` and `agy-tokens cost` now display `Priced Span` (first and last dates of named-model logs) and the new-token count of any unpriced/legacy models.
- **Hourly & Streak Analytics:** `collect_usage` (`CACHE_VERSION = 4`) now computes `active_days`, `current_streak_days`, `longest_streak_days`, `peak_hour`, `peak_hour_label`, and `favorite_model`.

## [1.4.0] - 2026-11-30

### Added
- **Zero-Dependency Interactive Tabbed TUI:** Running bare `agy-tokens` in an interactive terminal now launches a 6-tab TUI (`Overview`, `Models`, `Cost`, `Top`, `Activity`, `Quota`) with single-key navigation (`1`-`6`, arrows, `Tab`, `j`/`k` scroll), `d` to cycle day windows (`7d`/`14d`/`30d`/`All`), `s` to cycle surfaces, `r` to refresh, and `q`/`Esc` to quit. Automatically falls back to plain output when piped or run with `--no-tui`.
- **Quick Focused Subcommands:** Added `summary`, `daily`, `models` (`m`), `cost` (`c`), `top` (`t`), `activity` (`act`), `quota` (`q`), `full` (`all`), and `tui` views so single-section queries don't dump a wall of unrelated tables (`quota` skips transcript scanning for instant results).
- **Combinable Short Flags:** Added `-d`/`--days`, `-a`/`--all`, `-q`/`--quota`, `-s`/`--surface`, `-m`/`--by-model`, `-t`/`--top-conversations`, `-A`/`--activity`, `-c`/`--cost`, `-r`/`--refresh`, `-f`/`--format`, `-j`/`--json`, `-V`/`--version`, plus `--tui`/`--no-tui`.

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
