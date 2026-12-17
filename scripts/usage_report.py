#!/usr/bin/env python3
"""Local Antigravity 2.0 & agy CLI daily/all-time token usage reporter.

Reads local transcript.jsonl (with transcript_full.jsonl fallback) logs from
~/.gemini/antigravity/brain, ~/.gemini/antigravity-cli/brain, and
~/.gemini/antigravity-ide/brain, caches parsed per-file daily aggregates by
(mtime_ns, size), and reports exact input, cache read, and output token counts,
per-model breakdowns, top conversations, activity stats, approximate API-equivalent
costs, live quota pace/ETA, and CSV/Markdown/JSON exports without making any
LLM API calls.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import csv
from datetime import datetime, timedelta
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

__version__ = "1.5.1"

CACHE_VERSION = 4
SURFACES = ("app", "cli", "ide")
TUI_PERIODS: tuple[tuple[str, int], ...] = (
    ("Today", 1),
    ("All", 0),
    ("7d", 7),
    ("14d", 14),
    ("30d", 30),
)
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")
COMMAND_ALIASES: dict[str, str] = {
    "summary": "summary",
    "daily": "daily",
    "models": "models",
    "m": "models",
    "cost": "cost",
    "c": "cost",
    "top": "top",
    "t": "top",
    "activity": "activity",
    "act": "activity",
    "quota": "quota",
    "q": "quota",
    "full": "full",
    "all": "full",
    "tui": "tui",
}
TUI_TABS: tuple[str, ...] = ("Overview", "Models", "Cost", "Top", "Activity", "Quota")
_ISO_FRAC_RE = re.compile(r"\.(\d+)(?=[+-]\d{2}:\d{2}$|$)")
QUOTA_WINDOW_HOURS: dict[str, float] = {
    "5h": 5.0,
    "weekly": 168.0,
}

# Approximate reference USD rates per 1M tokens for optional --cost estimates.
# Users can override or extend via ~/.gemini/config/plugin_data/token-usage-tracker/pricing.json
# or --pricing-file.
DEFAULT_PRICING_PER_1M: dict[str, dict[str, float]] = {
    "gemini-4-neon": {"input": 1.25, "cache_read": 0.3125, "output": 10.0},
    "gemini-4-carbon": {"input": 0.60, "cache_read": 0.15, "output": 4.0},
    "gemini-4-hydrogen": {"input": 1.25, "cache_read": 0.3125, "output": 10.0},
    "gemini-pro-orchestrator": {"input": 1.25, "cache_read": 0.3125, "output": 10.0},
    "gemini-flash": {"input": 0.15, "cache_read": 0.0375, "output": 0.60},
    "gemini-3": {"input": 0.30, "cache_read": 0.075, "output": 2.50},
    "gemini-2.5-pro": {"input": 1.25, "cache_read": 0.3125, "output": 10.0},
    "gemini-2.5-flash": {"input": 0.15, "cache_read": 0.0375, "output": 0.60},
    "claude-opus": {"input": 5.0, "cache_read": 0.50, "output": 25.0},
    "claude-sonnet": {"input": 3.0, "cache_read": 0.30, "output": 15.0},
    "claude-haiku": {"input": 0.80, "cache_read": 0.08, "output": 4.0},
    "gpt-oss": {"input": 0.15, "cache_read": 0.075, "output": 0.60},
    "gpt-5": {"input": 2.50, "cache_read": 0.25, "output": 10.0},
    "gpt-4o": {"input": 2.50, "cache_read": 1.25, "output": 10.0},
}


def get_gemini_dir() -> Path:
    """Return the root ~/.gemini directory (overridable via ANTIGRAVITY_GEMINI_DIR)."""
    override = os.environ.get("ANTIGRAVITY_GEMINI_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".gemini"


def get_plugin_data_dir(gemini_dir: Path | None = None) -> Path:
    """Return the plugin_data directory under ~/.gemini/config/plugin_data."""
    root = gemini_dir if gemini_dir is not None else get_gemini_dir()
    return root / "config" / "plugin_data" / "token-usage-tracker"


def get_cache_path(gemini_dir: Path | None = None) -> Path:
    """Return the path to the local parsed-transcript cache file."""
    return get_plugin_data_dir(gemini_dir) / "cache.json"


def get_pricing_path(gemini_dir: Path | None = None) -> Path:
    """Return the default path to the optional custom pricing overrides JSON."""
    return get_plugin_data_dir(gemini_dir) / "pricing.json"


def _normalize_iso_timestamp(iso_ts: str) -> str:
    """Normalize Z/z suffixes and fractional seconds for Python 3.8-3.10 fromisoformat."""
    s = iso_ts.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    return _ISO_FRAC_RE.sub(lambda m: "." + m.group(1)[:6].ljust(6, "0"), s)


def parse_iso_local(iso_ts: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp string into the local timezone."""
    if not iso_ts:
        return None
    try:
        dt = datetime.fromisoformat(_normalize_iso_timestamp(iso_ts))
    except ValueError:
        return None
    if dt.year <= 1970:
        return dt
    try:
        return dt.astimezone()
    except (OSError, OverflowError, ValueError):
        return dt


def parse_local_date(iso_ts: str | None) -> str:
    """Convert an ISO-8601 timestamp to a local YYYY-MM-DD date string."""
    if not iso_ts:
        return "unknown"
    dt = parse_iso_local(iso_ts)
    if dt is not None:
        return dt.strftime("%Y-%m-%d")
    return iso_ts[:10] if len(iso_ts) >= 10 else "unknown"


def format_reset_time(iso_ts: str | None) -> str:
    """Format a quota reset timestamp for display, hiding epoch placeholders."""
    if not iso_ts:
        return "-"
    dt = parse_iso_local(iso_ts)
    if dt is None:
        return iso_ts[:16]
    if dt.year <= 1970:
        return "no active window"
    return dt.strftime("%Y-%m-%d %H:%M")


def format_duration(hours: float) -> str:
    """Format a positive duration in hours into a compact human-readable string."""
    total_minutes = max(0, int(round(hours * 60.0)))
    if total_minutes < 60:
        return f"{total_minutes}m"
    total_hours, mins = divmod(total_minutes, 60)
    days, rem_hours = divmod(total_hours, 24)
    if days > 0:
        return f"{days}d {rem_hours}h"
    return f"{rem_hours}h {mins}m"


def discover_transcripts(
    gemini_dir: Path,
    surface_filter: str | None = None,
) -> list[tuple[str, str, Path]]:
    """Return (source_surface, conversation_id, file_path) tuples."""
    surface_dirs = [
        ("app", gemini_dir / "antigravity" / "brain"),
        ("cli", gemini_dir / "antigravity-cli" / "brain"),
        ("ide", gemini_dir / "antigravity-ide" / "brain"),
    ]
    results: list[tuple[str, str, Path]] = []
    for surface, brain_dir in surface_dirs:
        if surface_filter and surface != surface_filter:
            continue
        if not brain_dir.is_dir():
            continue
        try:
            conv_dirs = sorted(brain_dir.iterdir())
        except OSError:
            continue
        for conv_dir in conv_dirs:
            if not conv_dir.is_dir():
                continue
            log_dir = conv_dir / ".system_generated" / "logs"
            if not log_dir.is_dir():
                continue
            compact_path = log_dir / "transcript.jsonl"
            full_path = log_dir / "transcript_full.jsonl"
            compact_nonempty = False
            if compact_path.is_file():
                try:
                    compact_nonempty = compact_path.stat().st_size > 0
                except OSError:
                    compact_nonempty = False
            if compact_nonempty:
                results.append((surface, conv_dir.name, compact_path))
            elif full_path.is_file():
                results.append((surface, conv_dir.name, full_path))
            elif compact_path.is_file():
                results.append((surface, conv_dir.name, compact_path))
    return results


def _empty_day_bucket() -> dict[str, Any]:
    return {
        "has_exact_tokens": False,
        "turns": 0,
        "user_inputs": 0,
        "input_tokens": 0,
        "cache_read_tokens": 0,
        "output_tokens": 0,
        "thinking_turns": 0,
        "tool_calls_total": 0,
        "errors": 0,
        "tools": {},
        "hours": {},
        "by_model": {},
    }


def parse_transcript_file(path: Path) -> dict[str, Any]:
    """Parse one transcript JSONL into per-date token, model, and activity aggregates."""
    daily: dict[str, dict[str, Any]] = {}
    has_exact_tokens = False
    first_date: str | None = None
    last_date: str | None = None

    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict):
                continue

            raw_ts = entry.get("created_at")
            dt = parse_iso_local(raw_ts)
            if dt is not None:
                day = dt.strftime("%Y-%m-%d")
                hour_key: str | None = str(dt.hour)
            else:
                day = parse_local_date(raw_ts)
                hour_key = None

            if day != "unknown":
                if first_date is None or day < first_date:
                    first_date = day
                if last_date is None or day > last_date:
                    last_date = day

            bucket = daily.get(day)
            if bucket is None:
                bucket = _empty_day_bucket()
                daily[day] = bucket

            step_type = entry.get("type")
            if step_type == "USER_INPUT":
                bucket["user_inputs"] += 1

            thinking = entry.get("thinking")
            if isinstance(thinking, str) and thinking.strip():
                bucket["thinking_turns"] += 1

            tool_calls = entry.get("tool_calls")
            if isinstance(tool_calls, list):
                bucket["tool_calls_total"] += len(tool_calls)
                tools_map: dict[str, int] = bucket["tools"]
                for tc in tool_calls:
                    if isinstance(tc, dict):
                        tname = tc.get("name")
                        if isinstance(tname, str) and tname.strip():
                            clean_t = tname.strip()
                            tools_map[clean_t] = tools_map.get(clean_t, 0) + 1

            err_val = entry.get("error")
            has_err = (
                (isinstance(err_val, str) and bool(err_val.strip()))
                or err_val is True
                or step_type == "ERROR_MESSAGE"
            )
            if has_err:
                bucket["errors"] += 1

            has_tok = any(
                k in entry
                for k in ("input_tokens", "output_tokens", "cache_read_tokens")
            )
            is_turn = has_tok or step_type == "PLANNER_RESPONSE"
            if hour_key is not None and (is_turn or step_type == "USER_INPUT"):
                hours_map: dict[str, int] = bucket["hours"]
                hours_map[hour_key] = hours_map.get(hour_key, 0) + 1

            if is_turn:
                bucket["turns"] += 1
                raw_model = entry.get("model")
                model_name = (
                    raw_model.strip()
                    if isinstance(raw_model, str) and raw_model.strip()
                    else "unspecified"
                )
                day_models: dict[str, dict[str, int]] = bucket["by_model"]
                mb = day_models.get(model_name)
                if mb is None:
                    mb = {
                        "turns": 0,
                        "input_tokens": 0,
                        "cache_read_tokens": 0,
                        "output_tokens": 0,
                    }
                    day_models[model_name] = mb
                mb["turns"] += 1
                if has_tok:
                    has_exact_tokens = True
                    bucket["has_exact_tokens"] = True
                    inp = int(entry.get("input_tokens") or 0)
                    cache_r = int(entry.get("cache_read_tokens") or 0)
                    out = int(entry.get("output_tokens") or 0)
                    bucket["input_tokens"] += inp
                    bucket["cache_read_tokens"] += cache_r
                    bucket["output_tokens"] += out
                    mb["input_tokens"] += inp
                    mb["cache_read_tokens"] += cache_r
                    mb["output_tokens"] += out

    return {
        "has_exact_tokens": has_exact_tokens,
        "first_date": first_date,
        "last_date": last_date,
        "daily": daily,
    }


def load_cache(cache_path: Path) -> dict[str, Any]:
    """Load cached per-file transcript summaries if valid."""
    if not cache_path.is_file():
        return {"version": CACHE_VERSION, "files": {}}
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        if (
            isinstance(data, dict)
            and data.get("version") == CACHE_VERSION
            and isinstance(data.get("files"), dict)
        ):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"version": CACHE_VERSION, "files": {}}


def save_cache(cache_path: Path, cache: dict[str, Any]) -> None:
    """Persist cache atomically; ignore read-only filesystem errors gracefully."""
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = cache_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(cache), encoding="utf-8")
        os.replace(tmp_path, cache_path)
    except OSError:
        pass


def _date_in_range(day: str, since: str | None, until: str | None) -> bool:
    """Return True if a YYYY-MM-DD date string matches optional inclusive bounds."""
    if since is None and until is None:
        return True
    if day == "unknown":
        return False
    if since is not None and day < since:
        return False
    if until is not None and day > until:
        return False
    return True


def _pick_top_model(conv_models: dict[str, dict[str, int]]) -> str:
    """Select the dominant model for a single conversation."""
    if not conv_models:
        return "-"
    best = min(
        conv_models.items(),
        key=lambda item: (
            item[0] == "unspecified",
            -(item[1]["input_tokens"] + item[1]["output_tokens"]),
            -(item[1]["input_tokens"] + item[1]["cache_read_tokens"] + item[1]["output_tokens"]),
            -item[1]["turns"],
            item[0],
        ),
    )
    return best[0]


def _compute_streaks(
    active_dates: list[str],
    today: datetime | None = None,
) -> tuple[int, int]:
    """Return (current_streak_days, longest_streak_days) from YYYY-MM-DD strings."""
    parsed_dates = []
    for ds in active_dates:
        if ds == "unknown":
            continue
        try:
            parsed_dates.append(datetime.strptime(ds, "%Y-%m-%d").date())
        except ValueError:
            continue
    if not parsed_dates:
        return 0, 0
    unique_dates = sorted(set(parsed_dates))

    longest = 1
    run = 1
    for i in range(1, len(unique_dates)):
        if (unique_dates[i] - unique_dates[i - 1]).days == 1:
            run += 1
            if run > longest:
                longest = run
        else:
            run = 1

    today_d = (today if today is not None else datetime.now()).date()
    if (today_d - unique_dates[-1]).days > 1:
        return 0, longest

    current = 1
    for i in range(len(unique_dates) - 1, 0, -1):
        if (unique_dates[i] - unique_dates[i - 1]).days == 1:
            current += 1
        else:
            break
    return current, longest


def collect_usage(
    gemini_dir: Path,
    refresh: bool = False,
    surface_filter: str | None = None,
    since: str | None = None,
    until: str | None = None,
    top_conversations: int = 10,
) -> dict[str, Any]:
    """Aggregate all-time, daily, per-model, conversation, and activity metrics."""
    cache_path = get_cache_path(gemini_dir)
    # Only prune stale cache entries when scanning all surfaces; filtered runs
    # must preserve cached parses for other surfaces.
    cache = {"version": CACHE_VERSION, "files": {}} if refresh else load_cache(cache_path)
    cached_files: dict[str, Any] = cache["files"]
    updated_cache_files: dict[str, Any] = (
        dict(cached_files) if surface_filter else {}
    )

    daily_totals: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "turns": 0,
            "user_inputs": 0,
            "input_tokens": 0,
            "cache_read_tokens": 0,
            "output_tokens": 0,
            "conversations": set(),
            "surfaces": set(),
        }
    )

    all_time: dict[str, Any] = {
        "conversations_total": 0,
        "conversations_with_exact_tokens": 0,
        "conversations_legacy_no_tokens": 0,
        "turns": 0,
        "user_inputs": 0,
        "input_tokens": 0,
        "cache_read_tokens": 0,
        "output_tokens": 0,
        "first_date": None,
        "last_date": None,
        "by_surface": defaultdict(
            lambda: {
                "conversations": 0,
                "turns": 0,
                "input_tokens": 0,
                "cache_read_tokens": 0,
                "output_tokens": 0,
            }
        ),
        "by_model": defaultdict(
            lambda: {
                "conversations": 0,
                "turns": 0,
                "input_tokens": 0,
                "cache_read_tokens": 0,
                "output_tokens": 0,
                "first_date": None,
                "last_date": None,
            }
        ),
    }

    thinking_turns = 0
    tool_calls_total = 0
    errors_total = 0
    tools_counter: dict[str, int] = defaultdict(int)
    hours_totals: dict[int, int] = defaultdict(int)
    conv_summaries: list[dict[str, Any]] = []

    date_filtered = since is not None or until is not None
    cache_dirty = False

    for surface, conv_id, path in discover_transcripts(gemini_dir, surface_filter):
        key = str(path)
        try:
            st = path.stat()
        except OSError:
            continue

        entry_cache = cached_files.get(key)
        if (
            entry_cache
            and entry_cache.get("mtime_ns") == st.st_mtime_ns
            and entry_cache.get("size") == st.st_size
            and isinstance(entry_cache.get("parsed"), dict)
        ):
            parsed = entry_cache["parsed"]
        else:
            parsed = parse_transcript_file(path)
            cache_dirty = True

        updated_cache_files[key] = {
            "mtime_ns": st.st_mtime_ns,
            "size": st.st_size,
            "parsed": parsed,
        }

        matched_days = [
            (day, vals)
            for day, vals in parsed.get("daily", {}).items()
            if _date_in_range(day, since, until)
        ]
        if date_filtered and not matched_days:
            continue

        conv_has_exact = False
        conv_first: str | None = None
        conv_last: str | None = None
        conv_turns = 0
        conv_user_inputs = 0
        conv_inp = 0
        conv_cache = 0
        conv_out = 0
        conv_models: dict[str, dict[str, Any]] = {}

        for day, vals in matched_days:
            if vals.get("has_exact_tokens"):
                conv_has_exact = True
            if day != "unknown":
                if conv_first is None or day < conv_first:
                    conv_first = day
                if conv_last is None or day > conv_last:
                    conv_last = day

            dt_row = daily_totals[day]
            d_turns = vals["turns"]
            d_uin = vals["user_inputs"]
            d_inp = vals["input_tokens"]
            d_cache = vals["cache_read_tokens"]
            d_out = vals["output_tokens"]

            dt_row["turns"] += d_turns
            dt_row["user_inputs"] += d_uin
            dt_row["input_tokens"] += d_inp
            dt_row["cache_read_tokens"] += d_cache
            dt_row["output_tokens"] += d_out
            dt_row["conversations"].add(conv_id)
            dt_row["surfaces"].add(surface)

            conv_turns += d_turns
            conv_user_inputs += d_uin
            conv_inp += d_inp
            conv_cache += d_cache
            conv_out += d_out

            thinking_turns += vals.get("thinking_turns", 0)
            tool_calls_total += vals.get("tool_calls_total", 0)
            errors_total += vals.get("errors", 0)
            for tname, tcount in vals.get("tools", {}).items():
                tools_counter[tname] += tcount
            for h_str, h_cnt in vals.get("hours", {}).items():
                try:
                    hours_totals[int(h_str)] += h_cnt
                except ValueError:
                    pass

            for mname, mvals in vals.get("by_model", {}).items():
                cm = conv_models.get(mname)
                if cm is None:
                    cm = {
                        "turns": 0,
                        "input_tokens": 0,
                        "cache_read_tokens": 0,
                        "output_tokens": 0,
                        "first_date": None,
                        "last_date": None,
                    }
                    conv_models[mname] = cm
                cm["turns"] += mvals["turns"]
                cm["input_tokens"] += mvals["input_tokens"]
                cm["cache_read_tokens"] += mvals["cache_read_tokens"]
                cm["output_tokens"] += mvals["output_tokens"]
                if day != "unknown":
                    if cm["first_date"] is None or day < cm["first_date"]:
                        cm["first_date"] = day
                    if cm["last_date"] is None or day > cm["last_date"]:
                        cm["last_date"] = day

        if not date_filtered and parsed.get("has_exact_tokens"):
            conv_has_exact = True

        all_time["conversations_total"] += 1
        if conv_has_exact:
            all_time["conversations_with_exact_tokens"] += 1
        else:
            all_time["conversations_legacy_no_tokens"] += 1

        surf_stat = all_time["by_surface"][surface]
        surf_stat["conversations"] += 1
        surf_stat["turns"] += conv_turns
        surf_stat["input_tokens"] += conv_inp
        surf_stat["cache_read_tokens"] += conv_cache
        surf_stat["output_tokens"] += conv_out

        all_time["turns"] += conv_turns
        all_time["user_inputs"] += conv_user_inputs
        all_time["input_tokens"] += conv_inp
        all_time["cache_read_tokens"] += conv_cache
        all_time["output_tokens"] += conv_out

        if conv_first and (all_time["first_date"] is None or conv_first < all_time["first_date"]):
            all_time["first_date"] = conv_first
        if conv_last and (all_time["last_date"] is None or conv_last > all_time["last_date"]):
            all_time["last_date"] = conv_last

        for mname, cm in conv_models.items():
            mstat = all_time["by_model"][mname]
            mstat["conversations"] += 1
            mstat["turns"] += cm["turns"]
            mstat["input_tokens"] += cm["input_tokens"]
            mstat["cache_read_tokens"] += cm["cache_read_tokens"]
            mstat["output_tokens"] += cm["output_tokens"]
            m_first = cm["first_date"]
            m_last = cm["last_date"]
            if m_first and (mstat["first_date"] is None or m_first < mstat["first_date"]):
                mstat["first_date"] = m_first
            if m_last and (mstat["last_date"] is None or m_last > mstat["last_date"]):
                mstat["last_date"] = m_last

        conv_in_total = conv_inp + conv_cache
        conv_summaries.append(
            {
                "conversation_id": conv_id,
                "surface": surface,
                "first_date": conv_first,
                "last_date": conv_last,
                "turns": conv_turns,
                "user_inputs": conv_user_inputs,
                "input_tokens": conv_inp,
                "cache_read_tokens": conv_cache,
                "output_tokens": conv_out,
                "new_tokens": conv_inp + conv_out,
                "total_context_tokens": conv_inp + conv_cache + conv_out,
                "cache_hit_pct": round(conv_cache / conv_in_total * 100.0, 1) if conv_in_total else 0.0,
                "top_model": _pick_top_model(conv_models),
            }
        )

    if cache_dirty or (
        not surface_filter and len(updated_cache_files) != len(cached_files)
    ):
        save_cache(cache_path, {"version": CACHE_VERSION, "files": updated_cache_files})

    daily_list = []
    active_dates: list[str] = []
    for day in sorted(daily_totals.keys(), reverse=True):
        row = daily_totals[day]
        inp = row["input_tokens"]
        cache_r = row["cache_read_tokens"]
        out = row["output_tokens"]
        if day != "unknown" and (row["turns"] > 0 or row["user_inputs"] > 0):
            active_dates.append(day)
        daily_list.append(
            {
                "date": day,
                "conversations": len(row["conversations"]),
                "surfaces": sorted(row["surfaces"]),
                "user_inputs": row["user_inputs"],
                "turns": row["turns"],
                "input_tokens": inp,
                "cache_read_tokens": cache_r,
                "output_tokens": out,
                "new_tokens": inp + out,
                "total_context_tokens": inp + cache_r + out,
            }
        )

    by_model_items: list[tuple[str, dict[str, Any]]] = []
    for model_name, mstat in all_time["by_model"].items():
        inp = mstat["input_tokens"]
        cache_r = mstat["cache_read_tokens"]
        out = mstat["output_tokens"]
        by_model_items.append(
            (
                model_name,
                {
                    "conversations": mstat["conversations"],
                    "turns": mstat["turns"],
                    "input_tokens": inp,
                    "cache_read_tokens": cache_r,
                    "output_tokens": out,
                    "new_tokens": inp + out,
                    "total_context_tokens": inp + cache_r + out,
                    "first_date": mstat["first_date"],
                    "last_date": mstat["last_date"],
                },
            )
        )
    by_model_items.sort(
        key=lambda item: (
            item[0] == "unspecified",
            -item[1]["new_tokens"],
            -item[1]["total_context_tokens"],
            -item[1]["turns"],
            item[0],
        )
    )

    conv_summaries.sort(
        key=lambda c: (
            -c["new_tokens"],
            -c["total_context_tokens"],
            -c["turns"],
            c["conversation_id"],
        )
    )
    top_limit = max(top_conversations, 10)

    total_turns = all_time["turns"]
    sorted_tools = sorted(tools_counter.items(), key=lambda kv: (-kv[1], kv[0]))
    current_streak, longest_streak = _compute_streaks(active_dates)
    peak_hour = (
        min(hours_totals.items(), key=lambda kv: (-kv[1], kv[0]))[0]
        if hours_totals
        else None
    )
    peak_hour_label = f"{peak_hour:02d}:00" if peak_hour is not None else "-"
    favorite_model = by_model_items[0][0] if by_model_items else "-"

    all_time_out = {
        "conversations_total": all_time["conversations_total"],
        "conversations_with_exact_tokens": all_time["conversations_with_exact_tokens"],
        "conversations_legacy_no_tokens": all_time["conversations_legacy_no_tokens"],
        "first_date": all_time["first_date"],
        "last_date": all_time["last_date"],
        "active_days": len(active_dates),
        "current_streak_days": current_streak,
        "longest_streak_days": longest_streak,
        "peak_hour": peak_hour,
        "peak_hour_label": peak_hour_label,
        "favorite_model": favorite_model,
        "user_inputs": all_time["user_inputs"],
        "turns": total_turns,
        "input_tokens": all_time["input_tokens"],
        "cache_read_tokens": all_time["cache_read_tokens"],
        "output_tokens": all_time["output_tokens"],
        "new_tokens": all_time["input_tokens"] + all_time["output_tokens"],
        "total_context_tokens": (
            all_time["input_tokens"]
            + all_time["cache_read_tokens"]
            + all_time["output_tokens"]
        ),
        "by_surface": dict(all_time["by_surface"]),
        "by_model": dict(by_model_items),
    }

    activity_out = {
        "thinking_turns": thinking_turns,
        "thinking_pct_of_turns": round(thinking_turns / total_turns * 100.0, 1) if total_turns else 0.0,
        "tool_calls_total": tool_calls_total,
        "avg_tools_per_turn": round(tool_calls_total / total_turns, 2) if total_turns else 0.0,
        "errors_total": errors_total,
        "error_rate_pct": round(errors_total / total_turns * 100.0, 2) if total_turns else 0.0,
        "top_tools": [{"name": name, "count": count} for name, count in sorted_tools[:15]],
    }

    return {
        "all_time": all_time_out,
        "daily": daily_list,
        "top_conversations": conv_summaries[:top_limit],
        "activity": activity_out,
        "filters": {
            "surface": surface_filter,
            "since": since,
            "until": until,
        },
    }


def fetch_live_quota() -> tuple[dict[str, Any] | None, str | None]:
    """Query `agy --print /usage --output-format json` (0 LLM tokens)."""
    agy_bin = shutil.which("agy")
    if not agy_bin:
        return None, "`agy` CLI not found on PATH."
    try:
        proc = subprocess.run(
            [agy_bin, "--print", "/usage", "--output-format", "json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            err = proc.stderr.strip() or f"exit code {proc.returncode}"
            return None, f"`agy /usage` failed ({err})."
        payload = json.loads(proc.stdout)
        return payload.get("command", {}).get("data"), None
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        return None, f"Could not read `agy /usage`: {exc}"


def compute_quota_analytics(
    quota_data: dict[str, Any] | None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Compute burn pace, safe budget per unit, and exhaustion ETA for quota buckets."""
    if not quota_data or not isinstance(quota_data.get("groups"), list):
        return []

    local_now = now if now is not None else datetime.now().astimezone()
    results: list[dict[str, Any]] = []

    for grp in quota_data["groups"]:
        gname = grp.get("name", "Model Group")
        for b in grp.get("buckets", []):
            raw_frac = float(b.get("remaining_fraction", 0.0))
            rem_frac = min(1.0, max(0.0, raw_frac))
            used_frac = max(0.0, 1.0 - rem_frac)
            window = str(b.get("window", ""))
            reset_raw = b.get("reset_time")
            reset_dt = parse_iso_local(reset_raw)
            unit = "day" if window == "weekly" else "hr"
            scale = 24.0 if window == "weekly" else 1.0

            item: dict[str, Any] = {
                "group": gname,
                "bucket": b.get("name", ""),
                "window": window,
                "unit": unit,
                "remaining_pct": round(rem_frac * 100.0, 1),
                "used_pct": round(used_frac * 100.0, 1),
                "reset_time": reset_raw,
                "reset_display": format_reset_time(reset_raw),
                "hours_until_reset": None,
                "safe_budget_per_unit": None,
                "pace_per_unit": None,
                "eta_hours": None,
                "status": "no_active_window",
            }

            if reset_dt is None or reset_dt.year <= 1970:
                results.append(item)
                continue

            cmp_now = local_now
            if reset_dt.tzinfo is not None and cmp_now.tzinfo is None:
                cmp_now = cmp_now.astimezone()
            elif reset_dt.tzinfo is None and cmp_now.tzinfo is not None:
                cmp_now = cmp_now.replace(tzinfo=None)

            hours_until_reset = max(0.0, (reset_dt - cmp_now).total_seconds() / 3600.0)
            item["hours_until_reset"] = round(hours_until_reset, 2)
            if hours_until_reset > 0:
                item["safe_budget_per_unit"] = round(
                    (rem_frac * 100.0) / (hours_until_reset / scale), 1
                )

            win_hours = QUOTA_WINDOW_HOURS.get(window)
            elapsed_hours = (win_hours - hours_until_reset) if win_hours is not None else None

            if rem_frac <= 0.0:
                item["status"] = "exhausted"
                item["eta_hours"] = 0.0
            elif elapsed_hours is None or elapsed_hours < 0.25 or used_frac <= 0.001:
                item["status"] = "warming_up"
            else:
                burn_per_hour = (used_frac * 100.0) / elapsed_hours
                item["pace_per_unit"] = round(burn_per_hour * scale, 1)
                eta_hours = (rem_frac * 100.0) / burn_per_hour
                item["eta_hours"] = round(eta_hours, 2)
                item["status"] = "tight" if eta_hours < hours_until_reset * 0.95 else "on_track"

            results.append(item)

    return results


def _format_quota_pace_line(q: dict[str, Any]) -> str | None:
    """Format a concise pace/budget/ETA summary string for a quota bucket."""
    status = q["status"]
    unit = q["unit"]
    if status == "no_active_window":
        return None
    if status == "exhausted":
        return "Exhausted (0.0% left until reset)"
    if status == "warming_up":
        if q["safe_budget_per_unit"] is not None:
            return f"Warming up | Safe budget: {q['safe_budget_per_unit']:.1f}%/{unit}"
        return "Warming up"
    parts = [f"Pace: {q['pace_per_unit']:.1f}%/{unit}"]
    if q["safe_budget_per_unit"] is not None:
        parts.append(f"Safe budget: {q['safe_budget_per_unit']:.1f}%/{unit}")
    if status == "tight" and q["eta_hours"] is not None:
        parts.append(f"ETA: ~{format_duration(q['eta_hours'])} (tight)")
    else:
        parts.append("On track")
    return " | ".join(parts)


def load_pricing_table(
    gemini_dir: Path,
    pricing_file: str | None = None,
) -> tuple[dict[str, dict[str, float]], str]:
    """Load default USD/1M pricing and merge optional custom pricing overrides."""
    table: dict[str, dict[str, float]] = {
        k: dict(v) for k, v in DEFAULT_PRICING_PER_1M.items()
    }
    source_label = "built-in reference defaults"

    override_path: Path | None = None
    explicit = False
    if pricing_file:
        override_path = Path(pricing_file).expanduser()
        explicit = True
    else:
        default_custom = get_pricing_path(gemini_dir)
        if default_custom.is_file():
            override_path = default_custom

    if override_path is None:
        return table, source_label

    if not override_path.is_file():
        raise ValueError(f"Pricing file not found: {override_path}")

    try:
        raw = json.loads(override_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read pricing file {override_path}: {exc}") from exc

    if not isinstance(raw, dict):
        raise ValueError(f"Pricing file {override_path} must contain a JSON object.")

    for model_key, rates in raw.items():
        if not isinstance(model_key, str) or not model_key.strip() or not isinstance(rates, dict):
            if explicit:
                raise ValueError(f"Invalid pricing entry for {model_key!r} in {override_path}.")
            continue
        if "input" not in rates or "output" not in rates:
            if explicit:
                raise ValueError(
                    f"Pricing entry {model_key!r} in {override_path} requires 'input' and 'output'."
                )
            continue
        try:
            inp_rate = float(rates["input"])
            out_rate = float(rates["output"])
            cache_rate = float(rates.get("cache_read", inp_rate))
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Non-numeric rate for {model_key!r} in {override_path}: {exc}"
            ) from exc
        table[model_key.strip().lower()] = {
            "input": inp_rate,
            "cache_read": cache_rate,
            "output": out_rate,
        }

    source_label = f"built-in defaults + {override_path}"
    return table, source_label


def lookup_model_pricing(
    model_name: str,
    pricing_table: dict[str, dict[str, float]],
) -> dict[str, float] | None:
    """Match a model name against exact keys or longest prefix; return None if unpriced."""
    clean = model_name.strip().lower()
    if not clean or clean == "unspecified":
        return None
    if clean in pricing_table:
        return pricing_table[clean]
    best_prefix = ""
    best_rates: dict[str, float] | None = None
    for prefix, rates in pricing_table.items():
        p_low = prefix.lower()
        if clean.startswith(p_low) and len(p_low) > len(best_prefix):
            best_prefix = p_low
            best_rates = rates
    return best_rates


def estimate_costs(
    by_model: dict[str, dict[str, Any]],
    pricing_table: dict[str, dict[str, float]],
    source_label: str,
) -> dict[str, Any]:
    """Estimate API-equivalent USD cost and prompt-caching savings across models."""
    priced_rows: list[dict[str, Any]] = []
    unpriced_models: list[str] = []
    total_actual = 0.0
    total_no_cache = 0.0
    priced_first_date: str | None = None
    priced_last_date: str | None = None
    unpriced_new_tokens = 0
    unpriced_cache_read_tokens = 0

    for model_name, mdata in by_model.items():
        rates = lookup_model_pricing(model_name, pricing_table)
        inp = mdata["input_tokens"]
        cache_r = mdata["cache_read_tokens"]
        out = mdata["output_tokens"]
        if rates is None:
            unpriced_models.append(model_name)
            unpriced_new_tokens += inp + out
            unpriced_cache_read_tokens += cache_r
            continue

        mf = mdata.get("first_date")
        ml = mdata.get("last_date")
        if mf and (priced_first_date is None or mf < priced_first_date):
            priced_first_date = mf
        if ml and (priced_last_date is None or ml > priced_last_date):
            priced_last_date = ml

        actual_usd = (
            inp * rates["input"]
            + cache_r * rates["cache_read"]
            + out * rates["output"]
        ) / 1_000_000.0
        no_cache_usd = (
            (inp + cache_r) * rates["input"]
            + out * rates["output"]
        ) / 1_000_000.0
        savings_usd = no_cache_usd - actual_usd

        total_actual += actual_usd
        total_no_cache += no_cache_usd
        priced_rows.append(
            {
                "model": model_name,
                "actual_usd": round(actual_usd, 4),
                "without_cache_usd": round(no_cache_usd, 4),
                "cache_savings_usd": round(savings_usd, 4),
            }
        )

    priced_rows.sort(key=lambda r: (-r["actual_usd"], r["model"]))
    total_savings = total_no_cache - total_actual
    savings_pct = (total_savings / total_no_cache * 100.0) if total_no_cache > 0 else 0.0

    return {
        "pricing_source": source_label,
        "disclaimer": "Estimated API equivalent (approximate USD based on local rate table).",
        "priced_first_date": priced_first_date,
        "priced_last_date": priced_last_date,
        "actual_usd": round(total_actual, 4),
        "without_cache_usd": round(total_no_cache, 4),
        "cache_savings_usd": round(total_savings, 4),
        "cache_savings_pct": round(savings_pct, 1),
        "models": priced_rows,
        "unpriced_models": unpriced_models,
        "unpriced_new_tokens": unpriced_new_tokens,
        "unpriced_cache_read_tokens": unpriced_cache_read_tokens,
    }


def fmt_int(n: int) -> str:
    """Format an integer with thousands separators."""
    return f"{n:,}"


def fmt_compact(n: int) -> str:
    """Format an integer compactly (e.g. 127.4M, 4.8K, 512)."""
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.1f}B"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 10_000:
        return f"{n / 1_000:.1f}K"
    return f"{n:,}"


def fmt_usd(amount: float) -> str:
    """Format a USD dollar figure cleanly."""
    return f"${amount:,.2f}"


def _visible_len(text: str) -> int:
    """Return printable width ignoring ANSI CSI escape sequences."""
    return len(_ANSI_RE.sub("", text))


def _truncate_ansi(text: str, max_width: int) -> str:
    """Truncate text to at most max_width visible characters while preserving ANSI codes."""
    if max_width <= 0:
        return ""
    out: list[str] = []
    vis = 0
    i = 0
    has_ansi = False
    while i < len(text):
        m = _ANSI_RE.match(text, i)
        if m:
            out.append(m.group(0))
            has_ansi = True
            i = m.end()
            continue
        if vis >= max_width:
            if has_ansi:
                out.append("\x1b[0m")
            break
        out.append(text[i])
        vis += 1
        i += 1
    return "".join(out)


def _pad_right_ansi(text: str, width: int) -> str:
    """Truncate/pad ANSI-formatted text to an exact visible width."""
    clipped = _truncate_ansi(text, width)
    pad = max(0, width - _visible_len(clipped))
    return clipped + (" " * pad)


def filter_daily_rows(
    daily: list[dict[str, Any]],
    days_limit: int | None,
) -> list[dict[str, Any]]:
    """Return daily rows clipped to the trailing N days when days_limit > 0."""
    if days_limit is not None and days_limit > 0:
        cutoff = (datetime.now() - timedelta(days=days_limit - 1)).strftime("%Y-%m-%d")
        return [d for d in daily if d["date"] == "unknown" or d["date"] >= cutoff]
    return daily


def _active_filter_summary(filters: dict[str, Any]) -> str | None:
    parts = []
    if filters.get("surface"):
        parts.append(f"surface={filters['surface']}")
    if filters.get("since"):
        parts.append(f"since={filters['since']}")
    if filters.get("until"):
        parts.append(f"until={filters['until']}")
    return ", ".join(parts) if parts else None


def format_csv(report: dict[str, Any], days_limit: int | None) -> str:
    """Render filtered daily rows as RFC-4180 CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "date",
            "conversations",
            "turns",
            "user_inputs",
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "new_tokens",
            "total_context_tokens",
            "surfaces",
        ]
    )
    for d in filter_daily_rows(report["daily"], days_limit):
        writer.writerow(
            [
                d["date"],
                d["conversations"],
                d["turns"],
                d["user_inputs"],
                d["input_tokens"],
                d["output_tokens"],
                d["cache_read_tokens"],
                d["new_tokens"],
                d["total_context_tokens"],
                ";".join(d["surfaces"]),
            ]
        )
    return buf.getvalue().rstrip("\r\n")


def format_markdown(
    report: dict[str, Any],
    days_limit: int | None,
    quota_analytics: list[dict[str, Any]] | None = None,
    quota_error: str | None = None,
    show_by_model: bool = False,
    top_n: int = 0,
    show_activity: bool = False,
    cost_estimate: dict[str, Any] | None = None,
) -> str:
    """Render token usage, optional breakdowns, and quota analytics as GitHub-flavored Markdown."""
    at = report["all_time"]
    total_in_all = at["input_tokens"] + at["cache_read_tokens"]
    cache_pct = (at["cache_read_tokens"] / total_in_all * 100.0) if total_in_all else 0.0
    lines: list[str] = ["## Antigravity Token Usage", ""]

    filter_str = _active_filter_summary(report.get("filters", {}))
    if filter_str:
        lines.append(f"- **Filters:** `{filter_str}`")
    lines.extend(
        [
            f"- **Span:** `{at['first_date'] or '-'}` -> `{at['last_date'] or '-'}`",
            f"- **Conversations:** {at['conversations_total']} total ({at['conversations_with_exact_tokens']} exact, {at['conversations_legacy_no_tokens']} legacy)",
            f"- **Activity:** {fmt_int(at['user_inputs'])} user prompts | {fmt_int(at['turns'])} model turns",
            f"- **New Tokens:** {fmt_int(at['new_tokens'])} (Input: {fmt_int(at['input_tokens'])} + Output: {fmt_int(at['output_tokens'])})",
            f"- **Cache Read:** {fmt_int(at['cache_read_tokens'])} ({cache_pct:.1f}% of total input context)",
            f"- **Total Context:** {fmt_int(at['total_context_tokens'])}",
        ]
    )

    if at["by_surface"]:
        lines.extend(
            [
                "",
                "### By Surface",
                "",
                "| Surface | Convs | Turns | New Tokens (I+O) | Cache Read |",
                "| :--- | ---: | ---: | ---: | ---: |",
            ]
        )
        for surf, sdata in sorted(at["by_surface"].items()):
            lines.append(
                f"| `{surf}` | {sdata['conversations']} | {sdata['turns']} | "
                f"{fmt_int(sdata['input_tokens'] + sdata['output_tokens'])} | "
                f"{fmt_int(sdata['cache_read_tokens'])} |"
            )

    if show_by_model and at.get("by_model"):
        lines.extend(
            [
                "",
                "### By Model",
                "",
                "| Model | Convs | Turns | Input | Output | Cache Read | New Tokens (I+O) |",
                "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for mname, mdata in at["by_model"].items():
            lines.append(
                f"| `{mname}` | {mdata['conversations']} | {mdata['turns']} | "
                f"{fmt_int(mdata['input_tokens'])} | {fmt_int(mdata['output_tokens'])} | "
                f"{fmt_int(mdata['cache_read_tokens'])} | {fmt_int(mdata['new_tokens'])} |"
            )

    if top_n > 0 and report.get("top_conversations"):
        rows = report["top_conversations"][:top_n]
        lines.extend(
            [
                "",
                f"### Top {len(rows)} Conversations",
                "",
                "| Conversation | Surface | Last Date | Turns | Cache Hit | Top Model | New Tokens (I+O) |",
                "| :--- | :--- | :--- | ---: | ---: | :--- | ---: |",
            ]
        )
        for c in rows:
            lines.append(
                f"| `{c['conversation_id'][:12]}` | `{c['surface']}` | {c['last_date'] or '-'} | "
                f"{c['turns']} | {c['cache_hit_pct']:.1f}% | `{c['top_model']}` | {fmt_int(c['new_tokens'])} |"
            )

    if show_activity and report.get("activity"):
        act = report["activity"]
        lines.extend(
            [
                "",
                "### Activity & Tool Calls",
                "",
                f"- **Thinking Turns:** {fmt_int(act['thinking_turns'])} ({act['thinking_pct_of_turns']:.1f}% of turns)",
                f"- **Tool Calls:** {fmt_int(act['tool_calls_total'])} ({act['avg_tools_per_turn']:.2f}/turn)",
                f"- **Errors:** {fmt_int(act['errors_total'])} ({act['error_rate_pct']:.2f}% of turns)",
            ]
        )
        if act["top_tools"]:
            top_str = ", ".join(f"`{t['name']}` ({fmt_int(t['count'])})" for t in act["top_tools"][:8])
            lines.append(f"- **Top Tools:** {top_str}")

    if cost_estimate is not None:
        lines.extend(
            [
                "",
                "### Estimated API Equivalent Cost (Approximate)",
                "",
                f"> {cost_estimate['disclaimer']} Source: `{cost_estimate['pricing_source']}`.",
                "",
            ]
        )
        if cost_estimate.get("priced_first_date"):
            lines.append(
                f"- **Priced Span:** `{cost_estimate['priced_first_date']}` -> `{cost_estimate['priced_last_date']}`"
            )
        lines.extend(
            [
                f"- **Estimated API Cost:** {fmt_usd(cost_estimate['actual_usd'])}",
                f"- **Without Cache:** {fmt_usd(cost_estimate['without_cache_usd'])}",
                f"- **Cache Savings:** {fmt_usd(cost_estimate['cache_savings_usd'])} ({cost_estimate['cache_savings_pct']:.1f}%)",
            ]
        )
        if cost_estimate["models"]:
            lines.extend(
                [
                    "",
                    "| Model | Est. Cost | Without Cache | Cache Savings |",
                    "| :--- | ---: | ---: | ---: |",
                ]
            )
            for m in cost_estimate["models"]:
                lines.append(
                    f"| `{m['model']}` | {fmt_usd(m['actual_usd'])} | "
                    f"{fmt_usd(m['without_cache_usd'])} | {fmt_usd(m['cache_savings_usd'])} |"
                )
        if cost_estimate["unpriced_models"]:
            unpriced = ", ".join(f"`{m}`" for m in cost_estimate["unpriced_models"])
            unpriced_tok = cost_estimate.get("unpriced_new_tokens", 0)
            tok_note = f" ({fmt_compact(unpriced_tok)} new tokens)" if unpriced_tok > 0 else ""
            lines.append(f"\n- **Unpriced Models:** {unpriced}{tok_note}")

    filtered = filter_daily_rows(report["daily"], days_limit)
    lines.extend(
        [
            "",
            f"### Daily Breakdown ({len(filtered)} days shown)",
            "",
            "| Date | Convs | Turns | Input | Output | Cache Read | New Tokens (I+O) |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for d in filtered:
        if (
            d["input_tokens"] == 0
            and d["output_tokens"] == 0
            and d["cache_read_tokens"] == 0
            and d["turns"] > 0
        ):
            inp_s = out_s = cache_s = "legacy"
            new_s = "(no logs)"
        else:
            inp_s = fmt_int(d["input_tokens"])
            out_s = fmt_int(d["output_tokens"])
            cache_s = fmt_int(d["cache_read_tokens"])
            new_s = fmt_int(d["new_tokens"])
        lines.append(
            f"| {d['date']} | {d['conversations']} | {d['turns']} | "
            f"{inp_s} | {out_s} | {cache_s} | {new_s} |"
        )

    if quota_analytics:
        lines.extend(
            [
                "",
                "### Live Quota Remaining (`agy /usage`)",
                "",
                "| Group | Bucket | Remaining | Resets | Pace & ETA |",
                "| :--- | :--- | ---: | :--- | :--- |",
            ]
        )
        for q in quota_analytics:
            pace_s = _format_quota_pace_line(q) or "-"
            lines.append(
                f"| {q['group']} | {q['bucket']} | {q['remaining_pct']:.1f}% | "
                f"{q['reset_display']} | {pace_s} |"
            )
    elif quota_error:
        lines.extend(["", "### Live Quota Unavailable", "", quota_error])

    return "\n".join(lines)


def _render_summary_lines(report: dict[str, Any]) -> list[str]:
    """Build lines for the top-level summary block."""
    at = report["all_time"]
    total_in_all = at["input_tokens"] + at["cache_read_tokens"]
    cache_pct = (at["cache_read_tokens"] / total_in_all * 100.0) if total_in_all else 0.0
    lines = ["=== ANTIGRAVITY TOKEN USAGE (ALL-TIME & DAILY) ==="]
    filter_str = _active_filter_summary(report.get("filters", {}))
    if filter_str:
        lines.append(f"Filters       : {filter_str}")
    lines.extend(
        [
            f"Span          : {at['first_date'] or '-'} -> {at['last_date'] or '-'}",
            (
                f"Conversations : {at['conversations_total']} total "
                f"({at['conversations_with_exact_tokens']} with exact token logs, "
                f"{at['conversations_legacy_no_tokens']} legacy without token fields)"
            ),
            (
                f"Activity      : {fmt_int(at['user_inputs'])} user prompts | "
                f"{fmt_int(at['turns'])} model turns"
            ),
            (
                f"New Tokens    : {fmt_int(at['new_tokens'])} "
                f"(Input: {fmt_int(at['input_tokens'])} + Output: {fmt_int(at['output_tokens'])})"
            ),
            (
                f"Cache Read    : {fmt_int(at['cache_read_tokens'])} "
                f"({cache_pct:.1f}% of total input context)"
            ),
            f"Total Context : {fmt_int(at['total_context_tokens'])}",
        ]
    )
    return lines


def _render_context_header_line(report: dict[str, Any]) -> str:
    """Build a compact 1-line span/filter context header for focused subcommands."""
    at = report["all_time"]
    parts = [f"Span: {at['first_date'] or '-'} -> {at['last_date'] or '-'}"]
    parts.append(f"{at['conversations_total']} convs")
    parts.append(f"{fmt_int(at['turns'])} turns")
    filter_str = _active_filter_summary(report.get("filters", {}))
    if filter_str:
        parts.append(filter_str)
    return "[" + " | ".join(parts) + "]"


def _render_surface_lines(report: dict[str, Any]) -> list[str]:
    """Build lines for the By Surface section."""
    by_surface = report["all_time"].get("by_surface") or {}
    if not by_surface:
        return []
    lines = ["--- By Surface ---"]
    for surf, sdata in sorted(by_surface.items()):
        lines.append(
            f"  {surf:<4} | convs: {sdata['conversations']:>3} | "
            f"turns: {sdata['turns']:>4} | "
            f"new: {fmt_int(sdata['input_tokens'] + sdata['output_tokens']):>12} | "
            f"cache: {fmt_int(sdata['cache_read_tokens']):>13}"
        )
    return lines


def _render_bar(
    fraction: float,
    bar_width: int,
    use_color: bool,
    fill_ansi: str = "\x1b[38;5;39m",
) -> str:
    """Render a compact horizontal progress/share bar."""
    clamped = min(1.0, max(0.0, fraction))
    filled = max(0, min(bar_width, int(round(clamped * bar_width))))
    empty = bar_width - filled
    if use_color:
        return f"{fill_ansi}{'█' * filled}\x1b[38;5;238m{'░' * empty}\x1b[0m"
    return f"{'#' * filled}{'-' * empty}"


def _render_model_lines(
    report: dict[str, Any],
    use_color: bool = False,
    show_bars: bool = False,
) -> list[str]:
    """Build lines for the By Model table."""
    by_model = report["all_time"].get("by_model") or {}
    if not by_model:
        return ["--- By Model ---", "  No model usage recorded for this selection."]
    model_w = max(12, min(32, max(len(m) for m in by_model)))
    total_new = max(1, report["all_time"]["new_tokens"])
    bar_col = " | Share" if show_bars else ""
    m_header = (
        f"{'Model':<{model_w}} | {'Conv':>4} | {'Turn':>5} | "
        f"{'Input':>11} | {'Output':>9} | {'CacheRead':>12} | {'NewTok(I+O)':>12}{bar_col}"
    )
    lines = ["--- By Model ---", m_header, "-" * (len(m_header) + (11 if show_bars else 0))]
    for mname, mdata in by_model.items():
        label = mname if len(mname) <= model_w else mname[: model_w - 3] + "..."
        row = (
            f"{label:<{model_w}} | {mdata['conversations']:>4} | {mdata['turns']:>5} | "
            f"{fmt_int(mdata['input_tokens']):>11} | {fmt_int(mdata['output_tokens']):>9} | "
            f"{fmt_int(mdata['cache_read_tokens']):>12} | {fmt_int(mdata['new_tokens']):>12}"
        )
        if show_bars:
            frac = mdata["new_tokens"] / total_new
            bar = _render_bar(frac, 10, use_color)
            row += f" | {bar} {frac * 100.0:4.1f}%"
        lines.append(row)
    return lines


def _render_top_conv_lines(report: dict[str, Any], top_n: int) -> list[str]:
    """Build lines for the Top Conversations table."""
    top_all = report.get("top_conversations") or []
    if top_n <= 0 or not top_all:
        return [f"--- Top {max(top_n, 0)} Conversations ---", "  No conversations recorded for this selection."]
    top_rows = top_all[:top_n]
    model_w = max(14, min(28, max(len(c["top_model"]) for c in top_rows)))
    t_header = (
        f"{'Conversation':<12} | {'Surf':<4} | {'LastDate':<10} | "
        f"{'Turn':>5} | {'Cache%':>6} | {'TopModel':<{model_w}} | {'NewTok(I+O)':>12}"
    )
    lines = [f"--- Top {len(top_rows)} Conversations ---", t_header, "-" * len(t_header)]
    for c in top_rows:
        cid = c["conversation_id"][:12]
        m_lbl = c["top_model"]
        if len(m_lbl) > model_w:
            m_lbl = m_lbl[: model_w - 3] + "..."
        lines.append(
            f"{cid:<12} | {c['surface']:<4} | {c['last_date'] or '-':<10} | "
            f"{c['turns']:>5} | {c['cache_hit_pct']:>5.1f}% | {m_lbl:<{model_w}} | "
            f"{fmt_int(c['new_tokens']):>12}"
        )
    return lines


def _render_activity_lines(report: dict[str, Any]) -> list[str]:
    """Build lines for the Activity & Tool Calls section."""
    act = report.get("activity")
    if not act:
        return ["--- Activity & Tool Calls ---", "  No activity recorded for this selection."]
    lines = [
        "--- Activity & Tool Calls ---",
        (
            f"  Thinking Turns : {fmt_int(act['thinking_turns'])} "
            f"({act['thinking_pct_of_turns']:.1f}% of model turns)"
        ),
        (
            f"  Tool Calls     : {fmt_int(act['tool_calls_total'])} "
            f"({act['avg_tools_per_turn']:.2f} per turn)"
        ),
        (
            f"  Errors         : {fmt_int(act['errors_total'])} "
            f"({act['error_rate_pct']:.2f}% of model turns)"
        ),
    ]
    if act["top_tools"]:
        top_str = ", ".join(f"{t['name']} ({fmt_int(t['count'])})" for t in act["top_tools"][:8])
        lines.append(f"  Top Tools      : {top_str}")
    return lines


def _render_cost_lines(
    cost_estimate: dict[str, Any] | None,
    use_color: bool = False,
    show_bars: bool = False,
) -> list[str]:
    """Build lines for the Estimated API Equivalent Cost section."""
    if cost_estimate is None:
        return ["--- Estimated API Equivalent Cost (approximate) ---", "  Cost data unavailable."]
    lines = [
        "--- Estimated API Equivalent Cost (approximate) ---",
        f"  Note           : {cost_estimate['disclaimer']}",
        f"  Pricing Source : {cost_estimate['pricing_source']}",
    ]
    if cost_estimate.get("priced_first_date"):
        lines.append(
            f"  Priced Span    : {cost_estimate['priced_first_date']} -> {cost_estimate['priced_last_date']}"
        )
    lines.extend(
        [
            f"  Estimated Cost : {fmt_usd(cost_estimate['actual_usd'])}",
            f"  Without Cache  : {fmt_usd(cost_estimate['without_cache_usd'])}",
            (
                f"  Cache Savings  : {fmt_usd(cost_estimate['cache_savings_usd'])} "
                f"({cost_estimate['cache_savings_pct']:.1f}%)"
            ),
        ]
    )
    if cost_estimate["models"]:
        c_w = max(12, min(32, max(len(m["model"]) for m in cost_estimate["models"])))
        max_cost = max(0.0001, max(m["actual_usd"] for m in cost_estimate["models"]))
        bar_col = " | Share" if show_bars else ""
        c_header = f"  {'Model':<{c_w}} | {'EstCost':>9} | {'NoCache':>9} | {'Saved':>9}{bar_col}"
        lines.append(c_header)
        lines.append("  " + "-" * (len(c_header) - 2 + (10 if show_bars else 0)))
        for m in cost_estimate["models"]:
            mlbl = m["model"] if len(m["model"]) <= c_w else m["model"][: c_w - 3] + "..."
            row = (
                f"  {mlbl:<{c_w}} | {fmt_usd(m['actual_usd']):>9} | "
                f"{fmt_usd(m['without_cache_usd']):>9} | {fmt_usd(m['cache_savings_usd']):>9}"
            )
            if show_bars:
                bar = _render_bar(m["actual_usd"] / max_cost, 12, use_color, fill_ansi="\x1b[38;5;220m")
                row += f" | {bar}"
            lines.append(row)
    if cost_estimate["unpriced_models"]:
        unpriced_tok = cost_estimate.get("unpriced_new_tokens", 0)
        tok_note = f" ({fmt_compact(unpriced_tok)} new tokens)" if unpriced_tok > 0 else ""
        lines.append(f"  Unpriced       : {', '.join(cost_estimate['unpriced_models'])}{tok_note}")
    return lines


def _render_daily_lines(report: dict[str, Any], days_limit: int | None) -> list[str]:
    """Build lines for the Daily Breakdown table."""
    filtered = filter_daily_rows(report["daily"], days_limit)
    header = (
        f"{'Date':<10} | {'Conv':>4} | {'Turn':>4} | "
        f"{'Input':>10} | {'Output':>9} | {'CacheRead':>12} | {'NewTok(I+O)':>12}"
    )
    lines = [f"--- Daily Breakdown ({len(filtered)} days shown) ---", header, "-" * len(header)]
    for d in filtered:
        if (
            d["input_tokens"] == 0
            and d["output_tokens"] == 0
            and d["cache_read_tokens"] == 0
            and d["turns"] > 0
        ):
            inp_s = out_s = cache_s = "legacy"
            new_s = "(no logs)"
        else:
            inp_s = fmt_int(d["input_tokens"])
            out_s = fmt_int(d["output_tokens"])
            cache_s = fmt_int(d["cache_read_tokens"])
            new_s = fmt_int(d["new_tokens"])
        lines.append(
            f"{d['date']:<10} | {d['conversations']:>4} | {d['turns']:>4} | "
            f"{inp_s:>10} | {out_s:>9} | "
            f"{cache_s:>12} | {new_s:>12}"
        )
    return lines


def _render_quota_lines(
    quota_analytics: list[dict[str, Any]] | None,
    quota_error: str | None,
    use_color: bool = False,
    show_bars: bool = False,
) -> list[str]:
    """Build lines for the Live Quota Remaining section."""
    if quota_analytics:
        lines = ["--- Live Quota Remaining (via agy /usage) ---"]
        for q in quota_analytics:
            rem_pct = q["remaining_pct"]
            bar_str = ""
            if show_bars:
                if rem_pct <= 15.0:
                    fill_ansi = "\x1b[38;5;196m"
                elif rem_pct <= 45.0:
                    fill_ansi = "\x1b[38;5;220m"
                else:
                    fill_ansi = "\x1b[38;5;42m"
                bar_str = f"[{_render_bar(rem_pct / 100.0, 14, use_color, fill_ansi=fill_ansi)}] "
            lines.append(
                f"  {q['group']:<21} | {q['bucket']:<26} | "
                f"{bar_str}{rem_pct:5.1f}% left | resets {q['reset_display']}"
            )
            pace_line = _format_quota_pace_line(q)
            if pace_line:
                if use_color:
                    if q["status"] == "exhausted":
                        pace_line = f"\x1b[38;5;196m{pace_line}\x1b[0m"
                    elif q["status"] == "tight":
                        pace_line = f"\x1b[38;5;220m{pace_line}\x1b[0m"
                    elif q["status"] == "on_track":
                        pace_line = f"\x1b[38;5;42m{pace_line}\x1b[0m"
                lines.append(f"    {pace_line}")
        return lines
    if quota_error:
        return ["--- Live Quota Unavailable ---", f"  {quota_error}"]
    return ["--- Live Quota Unavailable ---", "  No quota data returned."]


def print_report(
    report: dict[str, Any],
    days_limit: int | None,
    quota_analytics: list[dict[str, Any]] | None = None,
    quota_error: str | None = None,
    show_by_model: bool = False,
    top_n: int = 0,
    show_activity: bool = False,
    cost_estimate: dict[str, Any] | None = None,
) -> None:
    """Render the human-readable token usage, cost, activity, and quota report."""
    sections: list[list[str]] = [_render_summary_lines(report)]

    surface_lines = _render_surface_lines(report)
    if surface_lines:
        sections.append(surface_lines)
    if show_by_model and report["all_time"].get("by_model"):
        sections.append(_render_model_lines(report))
    if top_n > 0 and report.get("top_conversations"):
        sections.append(_render_top_conv_lines(report, top_n))
    if show_activity and report.get("activity"):
        sections.append(_render_activity_lines(report))
    if cost_estimate is not None:
        sections.append(_render_cost_lines(cost_estimate))

    sections.append(_render_daily_lines(report, days_limit))

    if quota_analytics or quota_error:
        sections.append(_render_quota_lines(quota_analytics, quota_error))

    print("\n\n".join("\n".join(sec) for sec in sections))


def print_focused_view(
    command: str,
    report: dict[str, Any] | None,
    days_limit: int | None,
    quota_analytics: list[dict[str, Any]] | None = None,
    quota_error: str | None = None,
    top_n: int = 10,
    cost_estimate: dict[str, Any] | None = None,
) -> None:
    """Print only the focused section requested by a short subcommand."""
    if command == "quota":
        print("\n".join(_render_quota_lines(quota_analytics, quota_error)))
        return

    assert report is not None
    if command in ("summary", "daily"):
        print_report(
            report,
            days_limit=days_limit,
            quota_analytics=quota_analytics,
            quota_error=quota_error,
        )
        return

    if command == "full":
        print_report(
            report,
            days_limit=days_limit,
            quota_analytics=quota_analytics,
            quota_error=quota_error,
            show_by_model=True,
            top_n=max(top_n, 10),
            show_activity=True,
            cost_estimate=cost_estimate,
        )
        return

    lines: list[str] = [_render_context_header_line(report), ""]
    if command == "models":
        lines.extend(_render_model_lines(report))
    elif command == "cost":
        lines.extend(_render_cost_lines(cost_estimate))
    elif command == "top":
        lines.extend(_render_top_conv_lines(report, max(top_n, 10) if top_n <= 0 else top_n))
    elif command == "activity":
        lines.extend(_render_activity_lines(report))
    print("\n".join(lines))


def _enable_windows_vt_mode() -> None:
    """Enable ANSI/VT100 processing on Windows console stdout when available."""
    if os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_ulong()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:
        pass


def _read_tui_key() -> str:
    """Read a single keypress cross-platform without echoing."""
    if os.name == "nt":
        import msvcrt

        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):
            ext = msvcrt.getwch()
            return {
                "K": "LEFT",
                "M": "RIGHT",
                "H": "UP",
                "P": "DOWN",
                "I": "PGUP",
                "Q": "PGDN",
            }.get(ext, "")
        if ch in ("\x03", "\x1b"):
            return "QUIT"
        if ch == "\t":
            return "NEXT"
        return ch

    import select
    import termios
    import tty

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch == "\x03":
            return "QUIT"
        if ch == "\x1b":
            rlist, _, _ = select.select([fd], [], [], 0.03)
            if not rlist:
                return "QUIT"
            seq1 = sys.stdin.read(1)
            if seq1 == "[":
                rlist2, _, _ = select.select([fd], [], [], 0.03)
                if not rlist2:
                    return ""
                seq2 = sys.stdin.read(1)
                if seq2 in ("5", "6"):
                    rlist3, _, _ = select.select([fd], [], [], 0.03)
                    if rlist3:
                        sys.stdin.read(1)
                    return "PGUP" if seq2 == "5" else "PGDN"
                return {"A": "UP", "B": "DOWN", "C": "RIGHT", "D": "LEFT"}.get(seq2, "")
            return ""
        if ch == "\t":
            return "NEXT"
        return ch
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def _period_to_since_until(
    days_val: int,
    today: datetime | None = None,
) -> tuple[str | None, str | None]:
    """Convert a TUI period days value (0=All, 1=Today, N=trailing N days) to inclusive bounds."""
    if days_val <= 0:
        return None, None
    ref = today if today is not None else datetime.now()
    today_str = ref.strftime("%Y-%m-%d")
    if days_val == 1:
        return today_str, today_str
    since_str = (ref - timedelta(days=days_val - 1)).strftime("%Y-%m-%d")
    return since_str, today_str


def _render_kpi_cards(
    report: dict[str, Any],
    width: int,
    use_color: bool,
) -> list[str]:
    """Render a 2x3 grid of rounded KPI summary cards inspired by Claude Code /stats."""
    at = report["all_time"]
    card_w = max(18, min(31, (width - 4) // 3))
    inner_w = card_w - 4

    c_border = "\x1b[38;5;240m" if use_color else ""
    c_label = "\x1b[38;5;245m" if use_color else ""
    c_val = "\x1b[1;97m" if use_color else ""
    c_accent = "\x1b[1;36m" if use_color else ""
    c_reset = "\x1b[0m" if use_color else ""

    def clip(txt: str) -> str:
        if len(txt) <= inner_w:
            return txt.ljust(inner_w)
        if inner_w <= 3:
            return txt[:inner_w]
        return txt[: inner_w - 3] + "..."

    def make_card(label: str, value: str, highlight: bool = False) -> list[str]:
        val_color = c_accent if highlight else c_val
        top = f"{c_border}╭{'─' * (card_w - 2)}╮{c_reset}"
        row1 = f"{c_border}│{c_reset} {c_label}{clip(label)}{c_reset} {c_border}│{c_reset}"
        row2 = f"{c_border}│{c_reset} {val_color}{clip(value)}{c_reset} {c_border}│{c_reset}"
        bot = f"{c_border}╰{'─' * (card_w - 2)}╯{c_reset}"
        return [top, row1, row2, bot]

    cards = [
        make_card("Sessions", f"{fmt_int(at['conversations_total'])} ({at['conversations_with_exact_tokens']} exact)"),
        make_card("Prompts / Turns", f"{fmt_int(at['user_inputs'])} / {fmt_int(at['turns'])}"),
        make_card(
            "Total Tokens",
            f"{fmt_compact(at['total_context_tokens'])} ({fmt_compact(at['new_tokens'])} new)",
            highlight=True,
        ),
        make_card("Active Days", f"{at.get('active_days', 0)}d (streak {at.get('current_streak_days', 0)}d)"),
        make_card("Peak Hour", at.get("peak_hour_label", "-")),
        make_card("Favorite Model", at.get("favorite_model", "-"), highlight=True),
    ]

    out_lines: list[str] = []
    for row_cards in (cards[:3], cards[3:]):
        for line_idx in range(4):
            out_lines.append(" ".join(card[line_idx] for card in row_cards))
    return out_lines


def _render_heatmap_lines(
    heatmap_daily: list[dict[str, Any]],
    width: int,
    use_color: bool,
    today: datetime | None = None,
) -> list[str]:
    """Render a multi-week GitHub-style daily token activity heatmap."""
    ref_date = (today if today is not None else datetime.now()).date()
    num_weeks = max(8, min(26, (width - 10) // 2))
    this_monday = ref_date - timedelta(days=ref_date.weekday())
    grid_start = this_monday - timedelta(weeks=num_weeks - 1)

    day_map = {d["date"]: d for d in heatmap_daily if d.get("date") != "unknown"}
    nonzero_vals = sorted(
        d["new_tokens"]
        for d in day_map.values()
        if d.get("new_tokens", 0) > 0
    )
    if len(nonzero_vals) >= 4:
        q1 = nonzero_vals[len(nonzero_vals) // 4]
        q2 = nonzero_vals[len(nonzero_vals) // 2]
        q3 = nonzero_vals[(len(nonzero_vals) * 3) // 4]
    elif nonzero_vals:
        mx = nonzero_vals[-1]
        q1, q2, q3 = max(1, mx // 4), max(1, mx // 2), max(1, (mx * 3) // 4)
    else:
        q1 = q2 = q3 = 1

    def cell_level(cell_date_str: str, is_future: bool) -> int:
        if is_future:
            return 0
        row = day_map.get(cell_date_str)
        if not row:
            return 0
        tok = row.get("new_tokens", 0)
        if tok <= 0:
            return 1 if row.get("turns", 0) > 0 else 0
        if tok <= q1:
            return 1
        if tok <= q2:
            return 2
        if tok <= q3:
            return 3
        return 4

    if use_color:
        glyphs = (
            "\x1b[38;5;238m▪ \x1b[0m",
            "\x1b[38;5;24m■ \x1b[0m",
            "\x1b[38;5;32m■ \x1b[0m",
            "\x1b[38;5;39m■ \x1b[0m",
            "\x1b[38;5;51m■ \x1b[0m",
        )
        c_dim = "\x1b[2m"
        c_title = "\x1b[1;36m"
        c_reset = "\x1b[0m"
    else:
        glyphs = (". ", "░ ", "▒ ", "▓ ", "█ ")
        c_dim = c_title = c_reset = ""

    month_chars = [" "] * (num_weeks * 2 + 3)
    prev_month = -1
    next_free = 0
    for w in range(num_weeks):
        col_mon = grid_start + timedelta(weeks=w)
        if w == 0 or col_mon.month != prev_month:
            if w * 2 >= next_free:
                lbl = col_mon.strftime("%b")
                for offset, ch in enumerate(lbl):
                    if w * 2 + offset < len(month_chars):
                        month_chars[w * 2 + offset] = ch
                next_free = w * 2 + 4
            prev_month = col_mon.month
    month_line = "     " + "".join(month_chars).rstrip()

    lines = [
        f"{c_title}Activity Heatmap (last {num_weeks} weeks){c_reset}",
        f"{c_dim}{month_line}{c_reset}",
    ]
    day_labels = ("Mon", "   ", "Wed", "   ", "Fri", "   ", "   ")
    for dow in range(7):
        row_cells: list[str] = []
        for w in range(num_weeks):
            cdate = grid_start + timedelta(weeks=w, days=dow)
            lvl = cell_level(cdate.strftime("%Y-%m-%d"), cdate > ref_date)
            row_cells.append(glyphs[lvl])
        lines.append(f"{c_dim}{day_labels[dow]}{c_reset}  {''.join(row_cells).rstrip()}")

    legend = f"     {c_dim}Less {c_reset}{''.join(glyphs)}{c_dim}More{c_reset}"
    lines.append(legend)
    return lines


def _format_fun_fact(report: dict[str, Any], cost_estimate: dict[str, Any] | None) -> str:
    """Build a crisp contextual comparison tagline for the bottom of Overview."""
    at = report["all_time"]
    total_ctx = at["total_context_tokens"]
    if total_ctx <= 0:
        return "No token activity in this period — press Up/Down to switch period."
    total_in = at["input_tokens"] + at["cache_read_tokens"]
    cache_pct = (at["cache_read_tokens"] / total_in * 100.0) if total_in else 0.0
    if total_ctx >= 780_000:
        mult = total_ctx / 780_000.0
        mult_s = f"~{int(round(mult)):,}x" if mult >= 10 else f"~{mult:.1f}x"
        base = f"You've processed {mult_s} more tokens than War and Peace."
    else:
        mult = total_ctx / 65_000.0
        base = f"You've processed ~{mult:.1f}x The Great Gatsby in context."
    extras = [f"Cache hit: {cache_pct:.1f}%"]
    if cost_estimate and cost_estimate.get("cache_savings_usd", 0.0) > 0:
        extras.append(f"Saved ~{fmt_usd(cost_estimate['cache_savings_usd'])}")
    return f"{base}  ({' | '.join(extras)})"


def _get_tui_body_lines(
    tab_index: int,
    report: dict[str, Any],
    cost_estimate: dict[str, Any] | None,
    quota_analytics: list[dict[str, Any]] | None,
    quota_error: str | None,
    quota_loaded: bool,
    days_limit: int | None,
    heatmap_daily: list[dict[str, Any]] | None = None,
    width: int = 100,
    use_color: bool = False,
) -> list[str]:
    """Return unclipped content lines for the selected TUI tab."""
    if tab_index == 0:
        cal_rows = heatmap_daily if heatmap_daily is not None else report["daily"]
        lines = _render_kpi_cards(report, width=width, use_color=use_color)
        lines.append("")
        lines.extend(_render_heatmap_lines(cal_rows, width=width, use_color=use_color))
        lines.append("")
        lines.append(_format_fun_fact(report, cost_estimate))
        surf = _render_surface_lines(report)
        if surf:
            lines.extend(["", *surf])
        lines.extend(["", *_render_daily_lines(report, days_limit=0)])
        return lines
    if tab_index == 1:
        return _render_model_lines(report, use_color=use_color, show_bars=True)
    if tab_index == 2:
        return _render_cost_lines(cost_estimate, use_color=use_color, show_bars=True)
    if tab_index == 3:
        return _render_top_conv_lines(report, top_n=20)
    if tab_index == 4:
        return _render_activity_lines(report)
    if not quota_loaded:
        return ["--- Live Quota Remaining (via agy /usage) ---", "  Loading live quota from `agy /usage`..."]
    return _render_quota_lines(quota_analytics, quota_error, use_color=use_color, show_bars=True)


def render_tui_screen(
    tab_index: int,
    report: dict[str, Any],
    cost_estimate: dict[str, Any] | None,
    quota_analytics: list[dict[str, Any]] | None,
    quota_error: str | None,
    quota_loaded: bool,
    days_limit: int | None,
    surface_filter: str | None,
    scroll_offset: int,
    width: int,
    height: int,
    use_color: bool = True,
    period_label: str | None = None,
    heatmap_daily: list[dict[str, Any]] | None = None,
) -> str:
    """Render one full terminal frame for the interactive tabbed TUI."""
    safe_w = max(56, width)
    safe_h = max(12, height)
    tab_idx = tab_index % len(TUI_TABS)

    if period_label is None:
        if days_limit == 1:
            period_label = "Today"
        elif days_limit == 0 or days_limit is None:
            period_label = "All"
        else:
            period_label = f"{days_limit}d"

    surf_label = surface_filter or "all"
    at = report["all_time"]
    span_str = f"{at['first_date'] or '-'} -> {at['last_date'] or '-'}"

    c_reset = "\x1b[0m" if use_color else ""
    c_active_tab = "\x1b[1;30;46m" if use_color else ""
    c_active_period = "\x1b[1;30;47m" if use_color else ""
    c_dim = "\x1b[2m" if use_color else ""
    c_cyan = "\x1b[1;36m" if use_color else ""

    tab_parts: list[str] = []
    for idx, label in enumerate(TUI_TABS, start=1):
        chip = f"[{idx}] {label}"
        if idx - 1 == tab_idx:
            tab_parts.append(f"{c_active_tab} {chip} {c_reset}" if use_color else f"*{chip}*")
        else:
            tab_parts.append(f"{c_dim} {chip} {c_reset}" if use_color else f" {chip} ")

    period_parts: list[str] = []
    known_labels = {lbl for lbl, _ in TUI_PERIODS}
    for lbl, _ in TUI_PERIODS:
        if lbl == period_label:
            period_parts.append(f"{c_active_period} {lbl} {c_reset}" if use_color else f"[{lbl}]")
        else:
            period_parts.append(f"{c_dim}{lbl}{c_reset}" if use_color else lbl)
    if period_label not in known_labels:
        tag = f"[{period_label}]"
        period_parts.append(f"{c_active_period} {period_label} {c_reset}" if use_color else tag)

    line1 = _truncate_ansi(" ".join(tab_parts), safe_w - 1)
    line2 = _truncate_ansi(
        f"{c_cyan}Period:{c_reset} {' '.join(period_parts)}  {c_dim}|{c_reset}  "
        f"{c_cyan}Span:{c_reset} {span_str}  {c_dim}|{c_reset}  {c_cyan}Surface:{c_reset} {surf_label}",
        safe_w - 1,
    )
    header_lines = [line1, line2, "-" * (safe_w - 1)]

    body_lines = _get_tui_body_lines(
        tab_index=tab_idx,
        report=report,
        cost_estimate=cost_estimate,
        quota_analytics=quota_analytics,
        quota_error=quota_error,
        quota_loaded=quota_loaded,
        days_limit=days_limit,
        heatmap_daily=heatmap_daily,
        width=safe_w,
        use_color=use_color,
    )
    body_height = max(4, safe_h - 6)
    max_scroll = max(0, len(body_lines) - body_height)
    clamped_scroll = max(0, min(scroll_offset, max_scroll))
    visible = [_truncate_ansi(ln, safe_w - 1) for ln in body_lines[clamped_scroll : clamped_scroll + body_height]]
    while len(visible) < body_height:
        visible.append("")

    if len(body_lines) > body_height:
        start_num = clamped_scroll + 1
        end_num = min(len(body_lines), clamped_scroll + body_height)
        scroll_info = f"Lines {start_num}-{end_num} of {len(body_lines)}"
    else:
        scroll_info = f"Showing all {len(body_lines)} lines"

    if safe_w >= 114:
        hotkeys = "[<-/->] Tabs  [Up/Down] Period (Today/All/7d/14d/30d)  [jk/PgUpDn] Scroll  [s] Surface  [r] Refresh  [q] Quit"
    elif safe_w >= 82:
        hotkeys = "[<-/->] Tabs  [Up/Down] Period  [jk] Scroll  [s] Surface  [r] Refresh  [q] Quit"
    else:
        hotkeys = "[<-/->] Tabs [Up/Down] Period [jk] Scroll [s] Surf [r] Ref [q] Quit"
    footer_lines = [
        "-" * (safe_w - 1),
        _truncate_ansi(f"{c_dim}{scroll_info}{c_reset}", safe_w - 1),
        _truncate_ansi(f"{c_dim}{hotkeys}{c_reset}", safe_w - 1),
    ]

    frame = "\n".join(header_lines + visible + footer_lines)
    if use_color:
        return "\x1b[H\x1b[2J" + frame
    return frame


def _is_tty(stream: Any) -> bool:
    """Safely check whether a stream is an interactive TTY."""
    fn = getattr(stream, "isatty", None)
    if not callable(fn):
        return False
    try:
        return bool(fn())
    except OSError:
        return False


def run_tui(
    gemini_dir: Path,
    initial_period_idx: int | None,
    initial_surface: str | None,
    since: str | None,
    until: str | None,
    pricing_table: dict[str, dict[str, float]],
    pricing_source: str,
    initial_refresh: bool = False,
    preload_quota: bool = False,
) -> int:
    """Run the interactive single-key tabbed terminal UI."""
    if not (_is_tty(sys.stdin) and _is_tty(sys.stdout)):
        print(
            "Error: Interactive TUI requires a TTY terminal (pass --no-tui or a subcommand like `models`, `cost`, `quota`).",
            file=sys.stderr,
        )
        return 1

    _enable_windows_vt_mode()
    use_color = not bool(os.environ.get("NO_COLOR"))

    period_idx: int | None = initial_period_idx
    custom_since = since
    custom_until = until
    surface_cycle: list[str | None] = [None, *SURFACES]
    surface_filter = initial_surface
    cached_full_rep: dict[str, Any] | None = None
    cached_full_surface: str | None = None
    has_cached_full = False

    def active_period_bounds() -> tuple[str, int, str | None, str | None]:
        if period_idx is None:
            return "Custom", 0, custom_since, custom_until
        lbl, dval = TUI_PERIODS[period_idx]
        p_since, p_until = _period_to_since_until(dval)
        return lbl, dval, p_since, p_until

    def load_data(force_refresh: bool) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
        nonlocal cached_full_rep, cached_full_surface, has_cached_full
        _, _, p_since, p_until = active_period_bounds()
        if force_refresh or not has_cached_full or cached_full_surface != surface_filter:
            cached_full_rep = collect_usage(
                gemini_dir,
                refresh=force_refresh,
                surface_filter=surface_filter,
                since=None,
                until=None,
                top_conversations=20,
            )
            cached_full_surface = surface_filter
            has_cached_full = True
        assert cached_full_rep is not None
        full_rep = cached_full_rep
        if p_since is None and p_until is None:
            rep = full_rep
        else:
            rep = collect_usage(
                gemini_dir,
                refresh=False,
                surface_filter=surface_filter,
                since=p_since,
                until=p_until,
                top_conversations=20,
            )
        cost = estimate_costs(rep["all_time"]["by_model"], pricing_table, pricing_source)
        return rep, cost, full_rep["daily"]

    report, cost_estimate, heatmap_daily = load_data(initial_refresh)
    quota_analytics: list[dict[str, Any]] | None = None
    quota_error: str | None = None
    quota_loaded = False
    if preload_quota:
        qdata, qerr = fetch_live_quota()
        quota_analytics = compute_quota_analytics(qdata) if qdata else None
        quota_error = qerr
        quota_loaded = True

    tab_index = 5 if preload_quota else 0
    scroll_offset = 0

    def draw() -> None:
        term = shutil.get_terminal_size((100, 28))
        p_label, p_days, _, _ = active_period_bounds()
        frame = render_tui_screen(
            tab_index=tab_index,
            report=report,
            cost_estimate=cost_estimate,
            quota_analytics=quota_analytics,
            quota_error=quota_error,
            quota_loaded=quota_loaded,
            days_limit=p_days,
            surface_filter=surface_filter,
            scroll_offset=scroll_offset,
            width=term.columns,
            height=term.lines,
            use_color=use_color,
            period_label=p_label,
            heatmap_daily=heatmap_daily,
        )
        sys.stdout.write(frame)
        sys.stdout.flush()

    sys.stdout.write("\x1b[?1049h\x1b[?25l")
    sys.stdout.flush()
    try:
        while True:
            draw()
            if tab_index == 5 and not quota_loaded:
                qdata, qerr = fetch_live_quota()
                quota_analytics = compute_quota_analytics(qdata) if qdata else None
                quota_error = qerr
                quota_loaded = True
                draw()

            try:
                key = _read_tui_key()
            except KeyboardInterrupt:
                break

            if key in ("QUIT", "q", "Q"):
                break
            if key in ("1", "2", "3", "4", "5", "6"):
                tab_index = int(key) - 1
                scroll_offset = 0
            elif key in ("RIGHT", "NEXT", "l"):
                tab_index = (tab_index + 1) % len(TUI_TABS)
                scroll_offset = 0
            elif key in ("LEFT", "h"):
                tab_index = (tab_index - 1) % len(TUI_TABS)
                scroll_offset = 0
            elif key in ("DOWN", "d", "D"):
                period_idx = 0 if period_idx is None else (period_idx + 1) % len(TUI_PERIODS)
                report, cost_estimate, heatmap_daily = load_data(False)
                scroll_offset = 0
            elif key == "UP":
                period_idx = (len(TUI_PERIODS) - 1) if period_idx is None else (period_idx - 1) % len(TUI_PERIODS)
                report, cost_estimate, heatmap_daily = load_data(False)
                scroll_offset = 0
            elif key == "j":
                term = shutil.get_terminal_size((100, 28))
                _, p_days, _, _ = active_period_bounds()
                body = _get_tui_body_lines(
                    tab_index, report, cost_estimate, quota_analytics, quota_error, quota_loaded, p_days,
                    heatmap_daily=heatmap_daily, width=max(56, term.columns), use_color=use_color,
                )
                body_h = max(4, term.lines - 6)
                scroll_offset = min(max(0, len(body) - body_h), scroll_offset + 1)
            elif key == "k":
                scroll_offset = max(0, scroll_offset - 1)
            elif key == "PGDN":
                term = shutil.get_terminal_size((100, 28))
                _, p_days, _, _ = active_period_bounds()
                body = _get_tui_body_lines(
                    tab_index, report, cost_estimate, quota_analytics, quota_error, quota_loaded, p_days,
                    heatmap_daily=heatmap_daily, width=max(56, term.columns), use_color=use_color,
                )
                body_h = max(4, term.lines - 6)
                scroll_offset = min(max(0, len(body) - body_h), scroll_offset + max(1, body_h - 2))
            elif key == "PGUP":
                body_h = max(4, shutil.get_terminal_size((100, 28)).lines - 6)
                scroll_offset = max(0, scroll_offset - max(1, body_h - 2))
            elif key in ("s", "S"):
                cur_idx = surface_cycle.index(surface_filter) if surface_filter in surface_cycle else 0
                surface_filter = surface_cycle[(cur_idx + 1) % len(surface_cycle)]
                report, cost_estimate, heatmap_daily = load_data(False)
                scroll_offset = 0
            elif key in ("r", "R"):
                if tab_index == 5:
                    quota_loaded = False
                    draw()
                    qdata, qerr = fetch_live_quota()
                    quota_analytics = compute_quota_analytics(qdata) if qdata else None
                    quota_error = qerr
                    quota_loaded = True
                else:
                    report, cost_estimate, heatmap_daily = load_data(True)
                    scroll_offset = 0
    finally:
        sys.stdout.write("\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()

    return 0


def configure_stdio() -> None:
    """Ensure UTF-8 output on Windows consoles without crashing on old streams."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except OSError:
                pass


def _validate_iso_date(value: str, flag_name: str, parser: argparse.ArgumentParser) -> str:
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        parser.error(f"{flag_name} must be in YYYY-MM-DD format (got {value!r}).")
    return value


def resolve_command(raw_cmd: str | None) -> str | None:
    """Map a positional subcommand or alias to its canonical view name."""
    if raw_cmd is None:
        return None
    return COMMAND_ALIASES.get(raw_cmd.strip().lower())


def should_launch_tui(
    args: argparse.Namespace,
    command: str | None,
    stdin_tty: bool,
    stdout_tty: bool,
) -> bool:
    """Return True when the CLI should launch the interactive tabbed TUI."""
    if args.no_tui or args.json or (args.format is not None and args.format != "text"):
        return False
    if args.tui or command == "tui":
        return True
    if command is not None:
        return False
    explicit_flags = (
        args.all
        or args.days is not None
        or args.by_model
        or args.cost
        or args.activity
        or args.top_conversations > 0
        or args.quota
        or args.since is not None
        or args.until is not None
        or args.surface is not None
    )
    if explicit_flags:
        return False
    return bool(stdin_tty and stdout_tty)


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="agy-tokens",
        description=(
            "Report daily and all-time Antigravity token usage. "
            "Run bare `agy-tokens` in a terminal for the interactive tabbed TUI, "
            "or pass a quick view: summary, daily, models (m), cost (c), top (t), "
            "activity (act), quota (q), full (all), tui."
        ),
    )
    parser.add_argument(
        "command",
        nargs="?",
        default=None,
        help="Optional quick view: summary, daily, models (m), cost (c), top (t), activity (act), quota (q), full (all), tui.",
    )
    parser.add_argument(
        "-d",
        "--days",
        type=int,
        default=None,
        help="Show last N days in daily table (0 for all days; default: 14, or all when --since/--until is set).",
    )
    parser.add_argument(
        "-a",
        "--all",
        action="store_true",
        help="Show all recorded days (same as --days 0).",
    )
    parser.add_argument(
        "--since",
        default=None,
        help="Filter metrics from YYYY-MM-DD (inclusive).",
    )
    parser.add_argument(
        "--until",
        default=None,
        help="Filter metrics through YYYY-MM-DD (inclusive).",
    )
    parser.add_argument(
        "-q",
        "--quota",
        action="store_true",
        help="Also query live remaining model quotas and burn pace via `agy --print /usage`.",
    )
    parser.add_argument(
        "-s",
        "--surface",
        choices=SURFACES,
        default=None,
        help="Filter usage to a single Antigravity surface (app, cli, or ide).",
    )
    parser.add_argument(
        "-m",
        "--by-model",
        action="store_true",
        help="Show per-model token usage breakdown.",
    )
    parser.add_argument(
        "-t",
        "--top-conversations",
        nargs="?",
        const=10,
        type=int,
        default=0,
        metavar="N",
        help="Show the top N heaviest conversations (default 10 when flag is passed).",
    )
    parser.add_argument(
        "-A",
        "--activity",
        action="store_true",
        help="Show thinking turns, tool-call counts, and error rate summary.",
    )
    parser.add_argument(
        "-c",
        "--cost",
        action="store_true",
        help="Show approximate API-equivalent USD cost and cache savings estimate.",
    )
    parser.add_argument(
        "--pricing-file",
        default=None,
        help="Path to a custom JSON model pricing override file (USD per 1M tokens).",
    )
    parser.add_argument(
        "-r",
        "--refresh",
        action="store_true",
        help="Ignore local file cache and re-scan all transcripts.",
    )
    parser.add_argument(
        "-f",
        "--format",
        choices=("text", "json", "csv", "md"),
        default=None,
        help="Output format: text (default), json, csv, or md.",
    )
    parser.add_argument(
        "-j",
        "--json",
        action="store_true",
        help="Output machine-readable JSON (shorthand for --format json).",
    )
    parser.add_argument(
        "--tui",
        action="store_true",
        help="Launch the interactive tabbed terminal UI.",
    )
    parser.add_argument(
        "--no-tui",
        action="store_true",
        help="Print plain text instead of launching the interactive TUI.",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    command = resolve_command(args.command)
    if args.command is not None and command is None:
        parser.error(
            f"Unknown view {args.command!r}. Choose from: "
            "summary, daily, models (m), cost (c), top (t), activity (act), quota (q), full (all), tui."
        )

    if args.days is not None and args.days < 0:
        parser.error("--days must be >= 0.")
    if args.top_conversations < 0:
        parser.error("--top-conversations must be >= 0.")
    if args.json and args.format is not None and args.format != "json":
        parser.error("--json cannot be combined with --format " + args.format + ".")

    since = _validate_iso_date(args.since, "--since", parser) if args.since else None
    until = _validate_iso_date(args.until, "--until", parser) if args.until else None
    if since and until and since > until:
        parser.error("--since must be on or before --until.")

    out_format = "json" if args.json else (args.format or "text")
    if args.all:
        days_limit = 0
    elif args.days is not None:
        days_limit = args.days
    elif since or until:
        days_limit = 0
    else:
        days_limit = 14

    gemini_dir = get_gemini_dir()
    launch_tui = should_launch_tui(
        args,
        command=command,
        stdin_tty=_is_tty(sys.stdin),
        stdout_tty=_is_tty(sys.stdout),
    )

    show_by_model = args.by_model or command in ("models", "full")
    show_cost = args.cost or command in ("cost", "full")
    show_activity = args.activity or command in ("activity", "full")
    top_n = args.top_conversations
    if command in ("top", "full") and top_n <= 0:
        top_n = 10
    want_quota = args.quota or command in ("quota", "full")

    pricing_table: dict[str, dict[str, float]] | None = None
    pricing_source = ""
    if show_cost or args.pricing_file or launch_tui:
        try:
            pricing_table, pricing_source = load_pricing_table(gemini_dir, args.pricing_file)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

    if launch_tui:
        assert pricing_table is not None
        period_day_map = {dval: idx for idx, (_, dval) in enumerate(TUI_PERIODS)}
        if since or until:
            initial_period_idx: int | None = None
        elif args.all:
            initial_period_idx = 1
        elif args.days is not None:
            initial_period_idx = period_day_map.get(args.days)
            if initial_period_idx is None:
                since, until = _period_to_since_until(args.days)
        else:
            initial_period_idx = 0
        return run_tui(
            gemini_dir=gemini_dir,
            initial_period_idx=initial_period_idx,
            initial_surface=args.surface,
            since=since,
            until=until,
            pricing_table=pricing_table,
            pricing_source=pricing_source,
            initial_refresh=args.refresh,
            preload_quota=args.quota,
        )

    # Fast path for `agy-tokens quota` in plain text mode: skip transcript scan.
    if command == "quota" and out_format == "text" and not (
        args.by_model or args.cost or args.activity or args.top_conversations > 0
    ):
        quota_data, quota_error = fetch_live_quota()
        quota_analytics = compute_quota_analytics(quota_data) if quota_data else None
        print_focused_view(
            "quota",
            report=None,
            days_limit=days_limit,
            quota_analytics=quota_analytics,
            quota_error=quota_error,
        )
        return 0

    report = collect_usage(
        gemini_dir,
        refresh=args.refresh,
        surface_filter=args.surface,
        since=since,
        until=until,
        top_conversations=top_n,
    )

    cost_estimate = (
        estimate_costs(report["all_time"]["by_model"], pricing_table, pricing_source)
        if pricing_table is not None and show_cost
        else None
    )

    quota_data, quota_error = fetch_live_quota() if want_quota else (None, None)
    quota_analytics = compute_quota_analytics(quota_data) if quota_data else None

    if out_format == "json":
        out = dict(report)
        if top_n > 0:
            out["top_conversations"] = report["top_conversations"][:top_n]
        if cost_estimate is not None:
            out["cost_estimate"] = cost_estimate
        if quota_data is not None:
            out["live_quota"] = quota_data
            if quota_analytics:
                out["quota_analytics"] = quota_analytics
        elif quota_error is not None:
            out["quota_error"] = quota_error
        print(json.dumps(out, indent=2))
    elif out_format == "csv":
        print(format_csv(report, days_limit=days_limit))
    elif out_format == "md":
        print(
            format_markdown(
                report,
                days_limit=days_limit,
                quota_analytics=quota_analytics,
                quota_error=quota_error,
                show_by_model=show_by_model,
                top_n=top_n,
                show_activity=show_activity,
                cost_estimate=cost_estimate,
            )
        )
    elif command is not None and command != "tui":
        print_focused_view(
            command,
            report=report,
            days_limit=days_limit,
            quota_analytics=quota_analytics,
            quota_error=quota_error,
            top_n=top_n,
            cost_estimate=cost_estimate,
        )
    else:
        print_report(
            report,
            days_limit=days_limit,
            quota_analytics=quota_analytics,
            quota_error=quota_error,
            show_by_model=show_by_model,
            top_n=top_n,
            show_activity=show_activity,
            cost_estimate=cost_estimate,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
