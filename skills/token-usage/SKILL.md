---
name: token-usage
description: >-
  Use this skill when the user asks to view their daily or all-time Antigravity
  token usage, cache read stats, or live quota summary.
---

# Antigravity Token Usage Tracker

Reads local `transcript_full.jsonl` (and `transcript.jsonl` fallback) session
logs across Antigravity 2.0, IDE, and `agy` CLI to report exact daily and
all-time `input_tokens`, `output_tokens`, and `cache_read_tokens`.

## Steps

1. Run the local reporter script directly (add `--all` for full history,
   `--quota` to include live model quota percentages, or `--surface app|cli|ide`
   to filter by surface):

   - **If `agy-tokens` is on PATH (macOS / Linux / Windows):**

     ```sh
     agy-tokens --all --quota
     ```

   - **macOS / Linux (bash / zsh):**

     ```bash
     python3 "$HOME/.gemini/config/plugins/token-usage-tracker/scripts/usage_report.py" --all --quota
     ```

   - **Windows (PowerShell):**

     ```powershell
     python "$env:USERPROFILE\.gemini\config\plugins\token-usage-tracker\scripts\usage_report.py" --all --quota
     ```

2. Present the all-time summary, daily table, and (if requested) live quota
   buckets concisely. Remind the user that running `agy-tokens` directly in a
   terminal prints the exact same report with **zero LLM token usage**.
