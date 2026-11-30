---
name: token-usage
description: >-
  Use this skill when the user asks to view their daily or all-time Antigravity
  token usage, per-model breakdown, cache read stats, API-equivalent cost
  estimate, top conversations, activity/tool stats, or live quota pace.
---

# Antigravity Token Usage Tracker

Reads local `transcript.jsonl` (falling back to `transcript_full.jsonl` when
needed) session logs across Antigravity 2.0, IDE, and `agy` CLI to report exact
daily, all-time, and per-model `input_tokens`, `output_tokens`, and
`cache_read_tokens`, plus optional top conversations, activity/tool stats,
approximate API-equivalent cost estimates, and live quota pace/ETA.

## Steps

1. Run the local reporter script in non-interactive mode using quick views
   (`models`, `cost`, `top`, `activity`, `quota`, `full`, `daily`) or flags
   (`-a`/`--all`, `-m`/`--by-model`, `-t`/`--top-conversations [N]`,
   `-c`/`--cost`, `-A`/`--activity`, `-q`/`--quota`, `-s`/`--surface app|cli|ide`,
   `--since YYYY-MM-DD`, `--until YYYY-MM-DD`, `-f`/`--format text|json|csv|md`):

   - **If `agy-tokens` is on `PATH` (macOS / Linux / Windows):**

     ```sh
     agy-tokens full
     ```

   - **Otherwise (directory-portable, relative to this `SKILL.md` file):**
     Resolve `../../scripts/usage_report.py` relative to the directory
     containing this `SKILL.md` (this works regardless of whether the plugin is
     installed globally, inside a workspace `.agents/plugins/` directory, or
     under a custom folder name).

     If you are invoking the default global install directly:

     - **macOS / Linux (bash / zsh):**

       ```bash
       python3 "$HOME/.gemini/config/plugins/token-usage-tracker/scripts/usage_report.py" full
       ```

     - **Windows (PowerShell):**

       ```powershell
       python "$env:USERPROFILE\.gemini\config\plugins\token-usage-tracker\scripts\usage_report.py" full
       ```

2. Present the summary, requested breakdowns, and live quota pace concisely.
   Remind the user that running `agy-tokens` directly in a terminal opens the
   visual interactive dashboard (`←`/`→` for tabs, `↑`/`↓` to switch periods
   `Today` → `All` → `7d` → `14d` → `30d`, or `agy-tokens cost`, `models`,
   `quota`, `top`, `activity` for instant single-view reports) with **zero LLM
   token usage**.
