---
name: token-usage
description: >-
  Use this skill when the user asks to view their daily or all-time Antigravity
  token usage, per-model breakdown, cache read stats, or live quota summary.
---

# Antigravity Token Usage Tracker

Reads local `transcript.jsonl` (falling back to `transcript_full.jsonl` when
needed) session logs across Antigravity 2.0, IDE, and `agy` CLI to report exact
daily, all-time, and per-model `input_tokens`, `output_tokens`, and
`cache_read_tokens`.

## Steps

1. Run the local reporter script directly (add `--all` for full history,
   `--by-model` for per-model breakdown, `--quota` to include live model quota
   percentages, `--surface app|cli|ide` to filter by surface, or `--json` for
   machine-readable output):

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

2. Present the all-time summary, per-model breakdown (when requested), daily
   table, and live quota buckets concisely. Remind the user that running
   `agy-tokens` directly in a terminal prints the exact same report with **zero
   LLM token usage**.
