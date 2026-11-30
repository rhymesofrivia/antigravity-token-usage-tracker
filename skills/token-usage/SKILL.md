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

1. Run the local reporter script directly with the flags matching the user's
   question (`--all`, `--by-model`, `--top-conversations [N]`, `--cost`,
   `--activity`, `--quota`, `--surface app|cli|ide`, `--since YYYY-MM-DD`,
   `--until YYYY-MM-DD`, `--format text|json|csv|md`):

   - **If `agy-tokens` is on `PATH` (macOS / Linux / Windows):**

     ```sh
     agy-tokens --all --by-model --quota
     ```

   - **Otherwise (directory-portable, relative to this `SKILL.md` file):**
     Resolve `../../scripts/usage_report.py` relative to the directory
     containing this `SKILL.md` (this works regardless of whether the plugin is
     installed globally, inside a workspace `.agents/plugins/` directory, or
     under a custom folder name).

     If you are invoking the default global install directly:

     - **macOS / Linux (bash / zsh):**

       ```bash
       python3 "$HOME/.gemini/config/plugins/token-usage-tracker/scripts/usage_report.py" --all --by-model --quota
       ```

     - **Windows (PowerShell):**

       ```powershell
       python "$env:USERPROFILE\.gemini\config\plugins\token-usage-tracker\scripts\usage_report.py" --all --by-model --quota
       ```

2. Present the summary, requested breakdowns, and live quota pace concisely.
   Remind the user that running `agy-tokens` directly in a terminal prints the
   exact same report with **zero LLM token usage**.
