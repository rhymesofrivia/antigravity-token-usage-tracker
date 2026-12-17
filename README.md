# Antigravity Token Usage Tracker

[![CI](https://github.com/rhymesofrivia/antigravity-token-usage-tracker/actions/workflows/ci.yml/badge.svg)](https://github.com/rhymesofrivia/antigravity-token-usage-tracker/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/rhymesofrivia/antigravity-token-usage-tracker)](https://github.com/rhymesofrivia/antigravity-token-usage-tracker/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A zero-dependency, privacy-preserving plugin and CLI tool for **Google Antigravity** (Desktop App, IDE, and `agy` CLI) that reports exact daily and all-time `input_tokens`, `cache_read_tokens`, and `output_tokens` directly from your local session transcripts — with **zero extra LLM token usage** when run from your terminal.

Works out of the box on **macOS**, **Linux**, and **Windows** (Python 3.8+, standard library only).

![Antigravity Token Usage Tracker interactive TUI demo](assets/demo.gif)

## Features

- **Interactive Visual TUI Dashboard (`agy-tokens`):** Run `agy-tokens` in any terminal for a Claude Code `/stats`-inspired dashboard with 2×3 KPI cards (`Sessions`, `Prompts / Turns`, `Total Tokens`, `Active Days` & streak, `Peak Hour`, `Favorite Model`), a 26-week activity heatmap, horizontal bar charts, live quota progress bars, and `↑`/`↓` period filtering (`Today` → `All` → `7d` → `14d` → `30d`) across all tabs.
- **Quick Focused Views & Combinable Short Flags:** Run `agy-tokens cost`, `models`, `quota`, `top`, `activity`, `daily`, or `full` (plus aliases `m`, `c`, `q`, `t`, `act`, `all`) or combine short flags like `agy-tokens -mcq`.
- **Exact & Fast Local Accounting:** Prefers compact `transcript.jsonl` (falling back to `transcript_full.jsonl`) across `antigravity`, `antigravity-cli`, and `antigravity-ide` for noticeably faster cold scans with identical token counts.
- **Per-Model Breakdown (`--by-model`):** See conversation counts, turns, input, output, and cache-read tokens broken down by model (and included automatically in `--json` output).
- **Top Conversations (`--top-conversations [N]`):** Rank your heaviest sessions with turns, cache hit %, dominant model, and new token totals.
- **Activity & Tool Metrics (`--activity`):** Summarize thinking turns, tool-call totals, top tools used, and error rates.
- **Hybrid Cost & Cache Savings (`--cost`):** Estimate API-equivalent USD cost and prompt-caching savings using built-in reference rates or your own `pricing.json` (`--pricing-file`).
- **Live Quota Pace & ETA (`--quota`):** Queries `agy --print /usage --output-format json` and calculates burn pace, safe budget per day/hour, and exhaustion ETA for weekly and 5-hour buckets.
- **Date Range & Multiple Exports (`--since`, `--until`, `--format`):** Filter every metric by inclusive date range and export as `text`, `json`, `csv`, or `md` (Markdown).
- **Fast Incremental Cache:** Caches parsed daily, model, and activity summaries by `(mtime_ns, size)` in `~/.gemini/config/plugin_data/token-usage-tracker/cache.json`.
- **Zero-Token Terminal Command (`agy-tokens`):** Run reports anytime without spending LLM tokens.
- **Antigravity Slash Command (`/token-usage`):** Includes a directory-portable `SKILL.md` so you can also ask the agent directly inside Antigravity.

## Example Output

```text
=== ANTIGRAVITY TOKEN USAGE (ALL-TIME & DAILY) ===
Span          : 2026-09-07 -> 2026-11-29
Conversations : 193 total (121 with exact token logs, 72 legacy without token fields)
Activity      : 1,652 user prompts | 11,689 model turns
New Tokens    : 124,526,834 (Input: 118,727,975 + Output: 5,798,859)
Cache Read    : 774,761,903 (86.7% of total input context)
Total Context : 899,288,737

--- By Surface ---
  app  | convs: 188 | turns: 11319 | new:  124,512,052 | cache:   774,761,903
  cli  | convs:   5 | turns:  370 | new:       14,782 | cache:             0

--- By Model ---
Model                        | Conv |  Turn |       Input |    Output |    CacheRead |  NewTok(I+O)
---------------------------------------------------------------------------------------------------
gemini-4-neon-high           |   18 |   531 |   6,120,410 |   142,300 |   41,850,120 |    6,262,710
gemini-4-hydrogen-high       |   11 |   224 |   1,980,220 |    64,110 |   12,440,500 |    2,044,330
...

--- Daily Breakdown (14 days shown) ---
Date       | Conv | Turn |      Input |    Output |    CacheRead |  NewTok(I+O)
-------------------------------------------------------------------------------
2026-11-29 |    5 |  111 |  6,098,410 |   163,858 |   19,274,619 |    6,262,268
...
```

## Installation

### macOS & Linux

One-line install:

```bash
curl -fsSL https://raw.githubusercontent.com/rhymesofrivia/antigravity-token-usage-tracker/main/install.sh | bash
```

Or clone and install locally:

```bash
git clone https://github.com/rhymesofrivia/antigravity-token-usage-tracker.git
cd antigravity-token-usage-tracker
./install.sh
```

### Windows (PowerShell)

One-line install:

```powershell
irm https://raw.githubusercontent.com/rhymesofrivia/antigravity-token-usage-tracker/main/install.ps1 | iex
```

Or clone and install locally:

```powershell
git clone https://github.com/rhymesofrivia/antigravity-token-usage-tracker.git
cd antigravity-token-usage-tracker
.\install.ps1
```

Both installers:
1. Copy the Antigravity plugin into `~/.gemini/config/plugins/token-usage-tracker`
2. Install the `agy-tokens` terminal command (`~/.local/bin/agy-tokens` on macOS/Linux; `%LOCALAPPDATA%\agy\bin\agy-tokens.cmd` or `%USERPROFILE%\.local\bin\agy-tokens.cmd` on Windows)

### Python Package (`uvx` / `pipx`)

If you only want the zero-dependency CLI via `pyproject.toml`:

```bash
# Run directly without installing permanently
uvx --from git+https://github.com/rhymesofrivia/antigravity-token-usage-tracker agy-tokens --by-model

# Or install globally with pipx
pipx install git+https://github.com/rhymesofrivia/antigravity-token-usage-tracker
```

## Usage

### 1. Interactive TUI (0 LLM Tokens)

Simply run:

```text
agy-tokens
```

Navigate with single keys:
- `←` / `→`, `1`–`6`, or `Tab` — Switch tabs (`Overview`, `Models`, `Cost`, `Top`, `Activity`, `Quota`)
- `↑` / `↓` (or `d`) — Switch period across **all** tabs (`Today` → `All` → `7d` → `14d` → `30d`) with live `Span` display
- `j` / `k` or `PgUp` / `PgDn` — Scroll long tables
- `s` — Cycle surface (`all` → `app` → `cli` → `ide`)
- `r` — Refresh transcripts (or re-fetch live quota on Tab 6)
- `q` / `Esc` — Quit

*(When piped or run with `--no-tui`, `--json`, or `--format`, it automatically outputs plain text/data so scripts never break.)*

### 2. Quick Focused Views & Short Flags

```text
agy-tokens models                       # Only per-model breakdown (alias: m)
agy-tokens cost                         # Only API-equivalent cost & cache savings (alias: c)
agy-tokens quota                        # Only live quota pace & ETA (alias: q; instant)
agy-tokens top                          # Only top 10 heaviest conversations (alias: t)
agy-tokens activity                     # Only thinking, tool calls & errors (alias: act)
agy-tokens daily                        # Only overview + daily breakdown
agy-tokens full                         # All sections + live quota (alias: all)
agy-tokens -mcq -d 7                    # Combinable short flags: models + cost + quota, 7 days
```

### 3. Full Flag Reference

```text
agy-tokens --no-tui                     # Plain text summary + last 14 days
agy-tokens -a / --all                   # Full all-time daily breakdown
agy-tokens -d / --days 30               # Last 30 days
agy-tokens --since 2026-11-01 --until 2026-11-30  # Inclusive date range
agy-tokens -m / --by-model              # Include per-model token usage table
agy-tokens -t / --top-conversations 10  # Top 10 heaviest conversations
agy-tokens -A / --activity              # Thinking turns, tool calls & error rate
agy-tokens -c / --cost                  # Estimated API cost & cache savings (USD)
agy-tokens -q / --quota                 # Live remaining quota, burn pace & ETA
agy-tokens -s / --surface app           # Filter by surface: app, cli, or ide
agy-tokens -f / --format md             # Output format: text, json, csv, or md
agy-tokens -r / --refresh               # Bypass cache and re-scan all transcripts
agy-tokens -j / --json                  # Shorthand for --format json
```

### Custom Pricing Override (`--cost`)

`--cost` uses built-in approximate USD/1M token rates for common model families (showing any unmatched models separately under `Unpriced`). To override or add rates, create `~/.gemini/config/plugin_data/token-usage-tracker/pricing.json` or pass `--pricing-file`:

```json
{
  "gemini-4-neon-high": { "input": 1.25, "cache_read": 0.3125, "output": 10.0 },
  "my-custom-model":    { "input": 2.00, "cache_read": 0.50,   "output": 8.0 }
}
```

### Inside Antigravity

Invoke the skill directly with `/token-usage`, or ask:
- *"Show my all-time and daily Antigravity token usage"*
- *"Show my token usage by model for the last 30 days and current quota"*
- *"Export my daily token usage report as JSON"*

## Privacy & Data Storage

- **100% local:** Reads only transcript files already stored on your disk under `~/.gemini/*/brain/`.
- **No network calls** (unless you pass `--quota`, which invokes your local `agy` CLI).
- **Isolated cache:** Parsed summaries are saved to `~/.gemini/config/plugin_data/token-usage-tracker/cache.json` (never inside the plugin folder).
- **Custom location:** Set `ANTIGRAVITY_GEMINI_DIR` to point the script at a non-default `.gemini` directory.

## Uninstall

- **macOS / Linux:** `./uninstall.sh` (add `--purge-cache` to also remove cached summaries)
- **Windows:** `.\uninstall.ps1` (add `-PurgeCache` to also remove cached summaries)

## Development & Tests

```bash
python -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)
