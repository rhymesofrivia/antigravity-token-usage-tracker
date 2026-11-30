#!/usr/bin/env python3
"""Local Antigravity 2.0 & agy CLI daily/all-time token usage reporter.

Reads local transcript.jsonl (with transcript_full.jsonl fallback) logs from
~/.gemini/antigravity/brain, ~/.gemini/antigravity-cli/brain, and
~/.gemini/antigravity-ide/brain, caches parsed per-file daily & model aggregates
by (mtime_ns, size), and reports exact input, cache read, and output token
counts without making any LLM API calls.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

__version__ = "1.2.0"

CACHE_VERSION = 2
SURFACES = ("app", "cli", "ide")
_ISO_FRAC_RE = re.compile(r"\.(\d+)(?=[+-]\d{2}:\d{2}$|$)")


def get_gemini_dir() -> Path:
    """Return the root ~/.gemini directory (overridable via ANTIGRAVITY_GEMINI_DIR)."""
    override = os.environ.get("ANTIGRAVITY_GEMINI_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".gemini"


def get_cache_path(gemini_dir: Path | None = None) -> Path:
    """Return the path to the local parsed-transcript cache file."""
    root = gemini_dir if gemini_dir is not None else get_gemini_dir()
    return (
        root
        / "config"
        / "plugin_data"
        / "token-usage-tracker"
        / "cache.json"
    )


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


def parse_transcript_file(path: Path) -> dict[str, Any]:
    """Parse one transcript JSONL into per-date and per-model token aggregates."""
    daily: dict[str, dict[str, int]] = {}
    by_model: dict[str, dict[str, int]] = {}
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

            day = parse_local_date(entry.get("created_at"))
            if day != "unknown":
                if first_date is None or day < first_date:
                    first_date = day
                if last_date is None or day > last_date:
                    last_date = day

            bucket = daily.setdefault(
                day,
                {
                    "turns": 0,
                    "user_inputs": 0,
                    "input_tokens": 0,
                    "cache_read_tokens": 0,
                    "output_tokens": 0,
                },
            )

            step_type = entry.get("type")
            if step_type == "USER_INPUT":
                bucket["user_inputs"] += 1

            has_tok = any(
                k in entry
                for k in ("input_tokens", "output_tokens", "cache_read_tokens")
            )
            if has_tok or step_type == "PLANNER_RESPONSE":
                bucket["turns"] += 1
                raw_model = entry.get("model")
                model_name = (
                    raw_model.strip()
                    if isinstance(raw_model, str) and raw_model.strip()
                    else "unspecified"
                )
                mb = by_model.setdefault(
                    model_name,
                    {
                        "turns": 0,
                        "input_tokens": 0,
                        "cache_read_tokens": 0,
                        "output_tokens": 0,
                    },
                )
                mb["turns"] += 1
                if has_tok:
                    has_exact_tokens = True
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
        "by_model": by_model,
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


def collect_usage(
    gemini_dir: Path,
    refresh: bool = False,
    surface_filter: str | None = None,
) -> dict[str, Any]:
    """Aggregate all-time and daily token metrics across discovered transcripts."""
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
            }
        ),
    }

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

        all_time["conversations_total"] += 1
        if parsed["has_exact_tokens"]:
            all_time["conversations_with_exact_tokens"] += 1
        else:
            all_time["conversations_legacy_no_tokens"] += 1

        surf_stat = all_time["by_surface"][surface]
        surf_stat["conversations"] += 1

        fdate = parsed.get("first_date")
        ldate = parsed.get("last_date")
        if fdate and (all_time["first_date"] is None or fdate < all_time["first_date"]):
            all_time["first_date"] = fdate
        if ldate and (all_time["last_date"] is None or ldate > all_time["last_date"]):
            all_time["last_date"] = ldate

        for day, vals in parsed["daily"].items():
            dt_row = daily_totals[day]
            dt_row["turns"] += vals["turns"]
            dt_row["user_inputs"] += vals["user_inputs"]
            dt_row["input_tokens"] += vals["input_tokens"]
            dt_row["cache_read_tokens"] += vals["cache_read_tokens"]
            dt_row["output_tokens"] += vals["output_tokens"]
            dt_row["conversations"].add(conv_id)
            dt_row["surfaces"].add(surface)

            all_time["turns"] += vals["turns"]
            all_time["user_inputs"] += vals["user_inputs"]
            all_time["input_tokens"] += vals["input_tokens"]
            all_time["cache_read_tokens"] += vals["cache_read_tokens"]
            all_time["output_tokens"] += vals["output_tokens"]

            surf_stat["turns"] += vals["turns"]
            surf_stat["input_tokens"] += vals["input_tokens"]
            surf_stat["cache_read_tokens"] += vals["cache_read_tokens"]
            surf_stat["output_tokens"] += vals["output_tokens"]

        for model_name, mvals in parsed.get("by_model", {}).items():
            mstat = all_time["by_model"][model_name]
            mstat["conversations"] += 1
            mstat["turns"] += mvals["turns"]
            mstat["input_tokens"] += mvals["input_tokens"]
            mstat["cache_read_tokens"] += mvals["cache_read_tokens"]
            mstat["output_tokens"] += mvals["output_tokens"]

    if cache_dirty or (
        not surface_filter and len(updated_cache_files) != len(cached_files)
    ):
        save_cache(cache_path, {"version": CACHE_VERSION, "files": updated_cache_files})

    daily_list = []
    for day in sorted(daily_totals.keys(), reverse=True):
        row = daily_totals[day]
        inp = row["input_tokens"]
        cache_r = row["cache_read_tokens"]
        out = row["output_tokens"]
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

    by_model_items: list[tuple[str, dict[str, int]]] = []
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

    all_time_out = {
        "conversations_total": all_time["conversations_total"],
        "conversations_with_exact_tokens": all_time["conversations_with_exact_tokens"],
        "conversations_legacy_no_tokens": all_time["conversations_legacy_no_tokens"],
        "first_date": all_time["first_date"],
        "last_date": all_time["last_date"],
        "user_inputs": all_time["user_inputs"],
        "turns": all_time["turns"],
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

    return {"all_time": all_time_out, "daily": daily_list}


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


def fmt_int(n: int) -> str:
    """Format an integer with thousands separators."""
    return f"{n:,}"


def print_report(
    report: dict[str, Any],
    days_limit: int | None,
    quota_data: dict[str, Any] | None,
    quota_error: str | None = None,
    show_by_model: bool = False,
) -> None:
    """Render the human-readable token usage and quota report."""
    at = report["all_time"]
    total_in_all = at["input_tokens"] + at["cache_read_tokens"]
    cache_pct = (at["cache_read_tokens"] / total_in_all * 100.0) if total_in_all else 0.0

    print("=== ANTIGRAVITY TOKEN USAGE (ALL-TIME & DAILY) ===")
    print(f"Span          : {at['first_date'] or '-'} -> {at['last_date'] or '-'}")
    print(
        f"Conversations : {at['conversations_total']} total "
        f"({at['conversations_with_exact_tokens']} with exact token logs, "
        f"{at['conversations_legacy_no_tokens']} legacy without token fields)"
    )
    print(
        f"Activity      : {fmt_int(at['user_inputs'])} user prompts | "
        f"{fmt_int(at['turns'])} model turns"
    )
    print(
        f"New Tokens    : {fmt_int(at['new_tokens'])} "
        f"(Input: {fmt_int(at['input_tokens'])} + Output: {fmt_int(at['output_tokens'])})"
    )
    print(
        f"Cache Read    : {fmt_int(at['cache_read_tokens'])} "
        f"({cache_pct:.1f}% of total input context)"
    )
    print(f"Total Context : {fmt_int(at['total_context_tokens'])}")

    if at["by_surface"]:
        print("\n--- By Surface ---")
        for surf, sdata in sorted(at["by_surface"].items()):
            print(
                f"  {surf:<4} | convs: {sdata['conversations']:>3} | "
                f"turns: {sdata['turns']:>4} | "
                f"new: {fmt_int(sdata['input_tokens'] + sdata['output_tokens']):>12} | "
                f"cache: {fmt_int(sdata['cache_read_tokens']):>13}"
            )

    if show_by_model and at.get("by_model"):
        print("\n--- By Model ---")
        model_w = max(12, min(36, max(len(m) for m in at["by_model"])))
        m_header = (
            f"{'Model':<{model_w}} | {'Conv':>4} | {'Turn':>5} | "
            f"{'Input':>11} | {'Output':>9} | {'CacheRead':>12} | {'NewTok(I+O)':>12}"
        )
        print(m_header)
        print("-" * len(m_header))
        for mname, mdata in at["by_model"].items():
            label = mname if len(mname) <= model_w else mname[: model_w - 3] + "..."
            print(
                f"{label:<{model_w}} | {mdata['conversations']:>4} | {mdata['turns']:>5} | "
                f"{fmt_int(mdata['input_tokens']):>11} | {fmt_int(mdata['output_tokens']):>9} | "
                f"{fmt_int(mdata['cache_read_tokens']):>12} | {fmt_int(mdata['new_tokens']):>12}"
            )

    daily = report["daily"]
    if days_limit is not None and days_limit > 0:
        cutoff = (datetime.now() - timedelta(days=days_limit - 1)).strftime("%Y-%m-%d")
        filtered = [d for d in daily if d["date"] == "unknown" or d["date"] >= cutoff]
    else:
        filtered = daily

    print(f"\n--- Daily Breakdown ({len(filtered)} days shown) ---")
    header = (
        f"{'Date':<10} | {'Conv':>4} | {'Turn':>4} | "
        f"{'Input':>10} | {'Output':>9} | {'CacheRead':>12} | {'NewTok(I+O)':>12}"
    )
    print(header)
    print("-" * len(header))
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
        print(
            f"{d['date']:<10} | {d['conversations']:>4} | {d['turns']:>4} | "
            f"{inp_s:>10} | {out_s:>9} | "
            f"{cache_s:>12} | {new_s:>12}"
        )

    if quota_data and isinstance(quota_data.get("groups"), list):
        print("\n--- Live Quota Remaining (via agy /usage) ---")
        for grp in quota_data["groups"]:
            gname = grp.get("name", "Model Group")
            for b in grp.get("buckets", []):
                rem = float(b.get("remaining_fraction", 0.0)) * 100.0
                reset_str = format_reset_time(b.get("reset_time"))
                print(
                    f"  {gname:<21} | {b.get('name', ''):<26} | "
                    f"{rem:5.1f}% left | resets {reset_str}"
                )
    elif quota_error:
        print(f"\n--- Live Quota Unavailable ---\n  {quota_error}")


def configure_stdio() -> None:
    """Ensure UTF-8 output on Windows consoles without crashing on old streams."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except OSError:
                pass


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="agy-tokens",
        description="Report daily and all-time Antigravity token usage.",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=14,
        help="Show last N days in daily table (0 for all days; default: 14).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Show all recorded days (same as --days 0).",
    )
    parser.add_argument(
        "--quota",
        action="store_true",
        help="Also query live remaining model quotas via `agy --print /usage`.",
    )
    parser.add_argument(
        "--surface",
        choices=SURFACES,
        default=None,
        help="Filter usage to a single Antigravity surface (app, cli, or ide).",
    )
    parser.add_argument(
        "--by-model",
        action="store_true",
        help="Show per-model token usage breakdown.",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Ignore local file cache and re-scan all transcripts.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output machine-readable JSON.",
    )
    parser.add_argument(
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

    days_limit = 0 if args.all else args.days
    report = collect_usage(
        get_gemini_dir(),
        refresh=args.refresh,
        surface_filter=args.surface,
    )
    quota_data, quota_error = fetch_live_quota() if args.quota else (None, None)

    if args.json:
        out = dict(report)
        if quota_data is not None:
            out["live_quota"] = quota_data
        elif quota_error is not None:
            out["quota_error"] = quota_error
        print(json.dumps(out, indent=2))
    else:
        print_report(
            report,
            days_limit=days_limit,
            quota_data=quota_data,
            quota_error=quota_error,
            show_by_model=args.by_model,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
