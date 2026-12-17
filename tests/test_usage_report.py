"""Unit tests for usage_report.py across platforms."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import usage_report  # noqa: E402


def write_jsonl(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(r) for r in records]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class UsageReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.gemini_dir = Path(self._tmp.name) / ".gemini[test]"
        self.gemini_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_discover_and_aggregate_exact_and_legacy(self) -> None:
        app_compact = (
            self.gemini_dir
            / "antigravity"
            / "brain"
            / "conv-1"
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        )
        # transcript_full.jsonl should be bypassed when non-empty transcript.jsonl exists
        app_full = app_compact.with_name("transcript_full.jsonl")
        write_jsonl(
            app_compact,
            [
                {"type": "USER_INPUT", "created_at": "2026-11-28T10:00:00Z"},
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-28T10:00:05Z",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 1000,
                    "cache_read_tokens": 4000,
                    "output_tokens": 250,
                },
            ],
        )
        write_jsonl(
            app_full,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-28T10:00:05Z",
                    "input_tokens": 99999,
                }
            ],
        )

        cli_legacy = (
            self.gemini_dir
            / "antigravity-cli"
            / "brain"
            / "conv-2"
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        )
        write_jsonl(
            cli_legacy,
            [
                {"type": "USER_INPUT", "created_at": "2026-10-01T12:00:00Z"},
                {"type": "PLANNER_RESPONSE", "created_at": "2026-10-01T12:01:00Z"},
            ],
        )

        report = usage_report.collect_usage(self.gemini_dir)
        at = report["all_time"]
        self.assertEqual(at["conversations_total"], 2)
        self.assertEqual(at["conversations_with_exact_tokens"], 1)
        self.assertEqual(at["conversations_legacy_no_tokens"], 1)
        self.assertEqual(at["user_inputs"], 2)
        self.assertEqual(at["turns"], 2)
        self.assertEqual(at["input_tokens"], 1000)
        self.assertEqual(at["cache_read_tokens"], 4000)
        self.assertEqual(at["output_tokens"], 250)
        self.assertEqual(at["new_tokens"], 1250)
        self.assertEqual(at["total_context_tokens"], 5250)
        self.assertIn("app", at["by_surface"])
        self.assertIn("cli", at["by_surface"])
        self.assertIn("gemini-4-neon-high", at["by_model"])
        self.assertIn("unspecified", at["by_model"])

    def test_fallback_to_full_when_compact_missing_or_empty(self) -> None:
        # Case 1: transcript.jsonl is missing -> use transcript_full.jsonl
        log_missing = (
            self.gemini_dir
            / "antigravity"
            / "brain"
            / "conv-missing"
            / ".system_generated"
            / "logs"
            / "transcript_full.jsonl"
        )
        write_jsonl(
            log_missing,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-29T09:00:00Z",
                    "model": "gemini-4-carbon-medium",
                    "input_tokens": 120,
                    "output_tokens": 30,
                }
            ],
        )

        # Case 2: transcript.jsonl exists but is 0 bytes -> fall back to transcript_full.jsonl
        log_empty_compact = (
            self.gemini_dir
            / "antigravity"
            / "brain"
            / "conv-empty"
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        )
        log_empty_full = log_empty_compact.with_name("transcript_full.jsonl")
        log_empty_compact.parent.mkdir(parents=True, exist_ok=True)
        log_empty_compact.write_text("", encoding="utf-8")
        write_jsonl(
            log_empty_full,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-29T09:05:00Z",
                    "model": "gemini-4-carbon-medium",
                    "input_tokens": 80,
                    "output_tokens": 20,
                }
            ],
        )

        discovered = usage_report.discover_transcripts(self.gemini_dir)
        self.assertEqual([p.name for _, _, p in discovered], ["transcript_full.jsonl", "transcript_full.jsonl"])
        report = usage_report.collect_usage(self.gemini_dir)
        self.assertEqual(report["all_time"]["input_tokens"], 200)
        self.assertEqual(report["all_time"]["output_tokens"], 50)

    def test_surface_filter_preserves_cache_for_other_surfaces(self) -> None:
        app_log = (
            self.gemini_dir
            / "antigravity"
            / "brain"
            / "conv-app"
            / ".system_generated"
            / "logs"
            / "transcript_full.jsonl"
        )
        cli_log = (
            self.gemini_dir
            / "antigravity-cli"
            / "brain"
            / "conv-cli"
            / ".system_generated"
            / "logs"
            / "transcript_full.jsonl"
        )
        write_jsonl(
            app_log,
            [{"input_tokens": 100, "output_tokens": 10, "created_at": "2026-11-29T00:00:00Z"}],
        )
        write_jsonl(
            cli_log,
            [{"input_tokens": 200, "output_tokens": 20, "created_at": "2026-11-29T00:00:00Z"}],
        )

        usage_report.collect_usage(self.gemini_dir)
        cache_before = usage_report.load_cache(usage_report.get_cache_path(self.gemini_dir))
        self.assertEqual(len(cache_before["files"]), 2)

        filtered = usage_report.collect_usage(self.gemini_dir, surface_filter="cli")
        self.assertEqual(filtered["all_time"]["input_tokens"], 200)
        cache_after = usage_report.load_cache(usage_report.get_cache_path(self.gemini_dir))
        self.assertEqual(len(cache_after["files"]), 2)

    def test_format_reset_time_hides_epoch(self) -> None:
        self.assertEqual(usage_report.format_reset_time("1970-01-01T00:00:00Z"), "no active window")
        self.assertEqual(usage_report.format_reset_time(None), "-")
        formatted = usage_report.format_reset_time("2026-12-03T09:55:00Z")
        self.assertRegex(formatted, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")

    def test_fetch_live_quota_missing_agy(self) -> None:
        with mock.patch("usage_report.shutil.which", return_value=None):
            data, err = usage_report.fetch_live_quota()
        self.assertIsNone(data)
        self.assertIsNotNone(err)
        self.assertIn("not found", err)

    def test_cli_json_output_with_env_override(self) -> None:
        log = (
            self.gemini_dir
            / "antigravity"
            / "brain"
            / "conv-json"
            / ".system_generated"
            / "logs"
            / "transcript_full.jsonl"
        )
        write_jsonl(
            log,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 50,
                    "output_tokens": 5,
                    "created_at": "2026-11-29T08:00:00Z",
                }
            ],
        )
        with mock.patch.dict(os.environ, {"ANTIGRAVITY_GEMINI_DIR": str(self.gemini_dir)}):
            with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf:
                rc = usage_report.main(["--all", "--json"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["all_time"]["new_tokens"], 55)
        self.assertIn("gemini-4-neon-high", parsed["all_time"]["by_model"])

    def test_by_model_aggregation_reconciliation_and_cli_flag(self) -> None:
        log1 = (
            self.gemini_dir
            / "antigravity"
            / "brain"
            / "conv-m1"
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        )
        log2 = (
            self.gemini_dir
            / "antigravity"
            / "brain"
            / "conv-m2"
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        )
        write_jsonl(
            log1,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-29T10:00:00Z",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 300,
                    "cache_read_tokens": 700,
                    "output_tokens": 50,
                },
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-29T10:01:00Z",
                    "model": "claude-sonnet-5-5-low",
                    "input_tokens": 500,
                    "cache_read_tokens": 200,
                    "output_tokens": 100,
                },
            ],
        )
        write_jsonl(
            log2,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-29T10:02:00Z",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 100,
                    "cache_read_tokens": 100,
                    "output_tokens": 20,
                },
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-29T10:03:00Z",
                    "input_tokens": 40,
                    "output_tokens": 10,
                },
            ],
        )

        report = usage_report.collect_usage(self.gemini_dir)
        at = report["all_time"]
        by_model = at["by_model"]
        self.assertEqual(
            list(by_model.keys()),
            ["claude-sonnet-5-5-low", "gemini-4-neon-high", "unspecified"],
        )
        self.assertEqual(by_model["gemini-4-neon-high"]["conversations"], 2)
        self.assertEqual(by_model["gemini-4-neon-high"]["turns"], 2)
        self.assertEqual(by_model["unspecified"]["turns"], 1)

        # Reconcile per-model totals against all_time totals
        self.assertEqual(sum(m["turns"] for m in by_model.values()), at["turns"])
        self.assertEqual(sum(m["input_tokens"] for m in by_model.values()), at["input_tokens"])
        self.assertEqual(
            sum(m["cache_read_tokens"] for m in by_model.values()), at["cache_read_tokens"]
        )
        self.assertEqual(sum(m["output_tokens"] for m in by_model.values()), at["output_tokens"])
        self.assertEqual(sum(m["new_tokens"] for m in by_model.values()), at["new_tokens"])

        with mock.patch.dict(os.environ, {"ANTIGRAVITY_GEMINI_DIR": str(self.gemini_dir)}):
            with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf_default:
                rc1 = usage_report.main(["--all"])
            with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf_model:
                rc2 = usage_report.main(["--all", "--by-model"])
        self.assertEqual(rc1, 0)
        self.assertEqual(rc2, 0)
        self.assertNotIn("--- By Model ---", buf_default.getvalue())
        self.assertIn("--- By Model ---", buf_model.getvalue())
        self.assertIn("gemini-4-neon-high", buf_model.getvalue())
        self.assertIn("unspecified", buf_model.getvalue())

    def test_timestamp_normalization_for_old_python(self) -> None:
        samples = [
            "2026-11-29T10:00:00.123456789Z",
            "2026-11-29T10:00:00.5z",
            "2026-11-29T10:00:00.12345+03:00",
        ]
        for ts in samples:
            dt = usage_report.parse_iso_local(ts)
            self.assertIsNotNone(dt, f"Failed to parse {ts}")
            self.assertEqual(dt.year, 2026)

        epoch_dt = usage_report.parse_iso_local("1970-01-01T00:00:00Z")
        self.assertIsNotNone(epoch_dt)
        self.assertEqual(epoch_dt.year, 1970)
        self.assertEqual(usage_report.parse_local_date("2026-11-29T10:00:00.123456789Z")[:4], "2026")

    def test_v3_cache_is_invalidated_and_rebuilt_as_v4(self) -> None:
        log = (
            self.gemini_dir
            / "antigravity"
            / "brain"
            / "conv-cache"
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        )
        write_jsonl(
            log,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 75,
                    "output_tokens": 25,
                    "created_at": "2026-11-29T11:00:00Z",
                }
            ],
        )
        cache_path = usage_report.get_cache_path(self.gemini_dir)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        st = log.stat()
        stale_v3 = {
            "version": 3,
            "files": {
                str(log): {
                    "mtime_ns": st.st_mtime_ns,
                    "size": st.st_size,
                    "parsed": {
                        "has_exact_tokens": True,
                        "first_date": "2026-11-29",
                        "last_date": "2026-11-29",
                        "daily": {},
                    },
                }
            },
        }
        cache_path.write_text(json.dumps(stale_v3), encoding="utf-8")

        report = usage_report.collect_usage(self.gemini_dir)
        self.assertEqual(report["all_time"]["new_tokens"], 100)
        self.assertIn("gemini-4-neon-high", report["all_time"]["by_model"])
        rebuilt = json.loads(cache_path.read_text(encoding="utf-8"))
        self.assertEqual(rebuilt["version"], usage_report.CACHE_VERSION)
        self.assertTrue(any(v.get("hours") for v in rebuilt["files"][str(log)]["parsed"]["daily"].values()))

    def test_since_until_filters_all_aggregates(self) -> None:
        log1 = (
            self.gemini_dir
            / "antigravity"
            / "brain"
            / "conv-range-1"
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        )
        log2 = (
            self.gemini_dir
            / "antigravity-cli"
            / "brain"
            / "conv-range-2"
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        )
        write_jsonl(
            log1,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-4-carbon-medium",
                    "input_tokens": 100,
                    "output_tokens": 10,
                    "created_at": "2026-10-01T12:00:00Z",
                },
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 200,
                    "cache_read_tokens": 400,
                    "output_tokens": 50,
                    "created_at": "2026-11-10T12:00:00Z",
                    "thinking": "step reasoning",
                    "tool_calls": [{"name": "read_file"}],
                },
            ],
        )
        write_jsonl(
            log2,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "claude-sonnet-5-5-low",
                    "input_tokens": 500,
                    "output_tokens": 100,
                    "created_at": "2026-11-25T12:00:00Z",
                }
            ],
        )

        report = usage_report.collect_usage(
            self.gemini_dir,
            since="2026-11-01",
            until="2026-11-15",
        )
        at = report["all_time"]
        self.assertEqual(at["conversations_total"], 1)
        self.assertEqual(at["new_tokens"], 250)
        self.assertEqual(list(at["by_model"].keys()), ["gemini-4-neon-high"])
        self.assertEqual(list(at["by_surface"].keys()), ["app"])
        self.assertEqual(len(report["daily"]), 1)
        self.assertEqual(report["daily"][0]["date"], "2026-11-10")
        self.assertEqual(len(report["top_conversations"]), 1)
        self.assertEqual(report["activity"]["thinking_turns"], 1)
        self.assertEqual(report["activity"]["tool_calls_total"], 1)

        # CLI with --since/--until should show full selected range, not default 14 days
        with mock.patch.dict(os.environ, {"ANTIGRAVITY_GEMINI_DIR": str(self.gemini_dir)}):
            with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf:
                rc = usage_report.main(["--since", "2026-10-01", "--until", "2026-11-15"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("2026-10-01", out)
        self.assertIn("2026-11-10", out)
        self.assertNotIn("2026-11-25", out)

    def test_top_conversations_ranking_and_cache_pct(self) -> None:
        small = (
            self.gemini_dir / "antigravity" / "brain" / "conv-small" / ".system_generated" / "logs" / "transcript.jsonl"
        )
        big = (
            self.gemini_dir / "antigravity" / "brain" / "conv-big" / ".system_generated" / "logs" / "transcript.jsonl"
        )
        write_jsonl(
            small,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-4-carbon-medium",
                    "input_tokens": 100,
                    "cache_read_tokens": 100,
                    "output_tokens": 20,
                    "created_at": "2026-11-28T10:00:00Z",
                }
            ],
        )
        write_jsonl(
            big,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 1000,
                    "cache_read_tokens": 9000,
                    "output_tokens": 500,
                    "created_at": "2026-11-29T10:00:00Z",
                }
            ],
        )

        report = usage_report.collect_usage(self.gemini_dir, top_conversations=1)
        top = report["top_conversations"]
        self.assertEqual(top[0]["conversation_id"], "conv-big")
        self.assertEqual(top[0]["cache_hit_pct"], 90.0)
        self.assertEqual(top[0]["top_model"], "gemini-4-neon-high")

        with mock.patch.dict(os.environ, {"ANTIGRAVITY_GEMINI_DIR": str(self.gemini_dir)}):
            with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf:
                rc = usage_report.main(["--all", "--top-conversations", "1"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("--- Top 1 Conversations ---", out)
        self.assertIn("conv-big", out)
        self.assertNotIn("conv-small", out)

    def test_activity_tool_calls_thinking_and_errors(self) -> None:
        log = (
            self.gemini_dir / "antigravity" / "brain" / "conv-act" / ".system_generated" / "logs" / "transcript.jsonl"
        )
        write_jsonl(
            log,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-29T10:00:00Z",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 100,
                    "output_tokens": 20,
                    "thinking": "planning steps",
                    "tool_calls": [{"name": "read_file"}, {"name": "run_command"}],
                },
                {
                    "type": "ERROR_MESSAGE",
                    "created_at": "2026-11-29T10:01:00Z",
                    "error": "Tool timed out",
                },
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-29T10:02:00Z",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 80,
                    "output_tokens": 10,
                    "tool_calls": [{"name": "read_file"}],
                },
            ],
        )

        report = usage_report.collect_usage(self.gemini_dir)
        act = report["activity"]
        self.assertEqual(act["thinking_turns"], 1)
        self.assertEqual(act["tool_calls_total"], 3)
        self.assertEqual(act["errors_total"], 1)
        self.assertEqual(act["top_tools"][0], {"name": "read_file", "count": 2})

        with mock.patch.dict(os.environ, {"ANTIGRAVITY_GEMINI_DIR": str(self.gemini_dir)}):
            with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf:
                rc = usage_report.main(["--all", "--activity"])
        self.assertEqual(rc, 0)
        self.assertIn("--- Activity & Tool Calls ---", buf.getvalue())
        self.assertIn("read_file (2)", buf.getvalue())

    def test_cost_estimation_defaults_custom_pricing_and_unpriced(self) -> None:
        log = (
            self.gemini_dir / "antigravity" / "brain" / "conv-cost" / ".system_generated" / "logs" / "transcript.jsonl"
        )
        write_jsonl(
            log,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-29T10:00:00Z",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 1_000_000,
                    "cache_read_tokens": 2_000_000,
                    "output_tokens": 500_000,
                },
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-29T10:01:00Z",
                    "model": "mystery-model-x",
                    "input_tokens": 100_000,
                    "output_tokens": 10_000,
                },
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-29T10:02:00Z",
                    "input_tokens": 50_000,
                    "output_tokens": 5_000,
                },
            ],
        )
        report = usage_report.collect_usage(self.gemini_dir)
        table, src = usage_report.load_pricing_table(self.gemini_dir)
        est = usage_report.estimate_costs(report["all_time"]["by_model"], table, src)
        # 1M*1.25 + 2M*0.3125 + 0.5M*10.0 = 1.25 + 0.625 + 5.0 = 6.875
        # no cache: 3M*1.25 + 0.5M*10.0 = 3.75 + 5.0 = 8.75 -> savings = 1.875
        self.assertAlmostEqual(est["actual_usd"], 6.875, places=4)
        self.assertAlmostEqual(est["without_cache_usd"], 8.75, places=4)
        self.assertAlmostEqual(est["cache_savings_usd"], 1.875, places=4)
        self.assertIn("mystery-model-x", est["unpriced_models"])
        self.assertIn("unspecified", est["unpriced_models"])

        custom_pricing = Path(self._tmp.name) / "custom_pricing.json"
        custom_pricing.write_text(
            json.dumps({"mystery-model-x": {"input": 10.0, "cache_read": 1.0, "output": 20.0}}),
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"ANTIGRAVITY_GEMINI_DIR": str(self.gemini_dir)}):
            with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf:
                rc = usage_report.main(["--cost", "--pricing-file", str(custom_pricing), "--json"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["cost_estimate"]["unpriced_models"], ["unspecified"])
        # mystery-model-x: 0.1M*10 + 0.01M*20 = 1.20 -> total 6.875 + 1.2 = 8.075
        self.assertAlmostEqual(parsed["cost_estimate"]["actual_usd"], 8.075, places=4)

        with mock.patch.dict(os.environ, {"ANTIGRAVITY_GEMINI_DIR": str(self.gemini_dir)}):
            with mock.patch("sys.stderr", new_callable=lambda: _CaptureIO()):
                rc_err = usage_report.main(["--cost", "--pricing-file", str(Path(self._tmp.name) / "missing.json")])
        self.assertEqual(rc_err, 2)

    def test_quota_analytics_pace_safe_budget_and_eta(self) -> None:
        now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
        quota_payload = {
            "groups": [
                {
                    "name": "Gemini Models",
                    "buckets": [
                        {
                            "name": "Weekly Limit Remaining",
                            "window": "weekly",
                            "remaining_fraction": 0.40,
                            # 48h remaining out of 168h => 120h elapsed, 60% used => 12%/day pace, 80h ETA (>48h => on_track)
                            "reset_time": (now + timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        },
                        {
                            "name": "Five Hour Limit Remaining",
                            "window": "5h",
                            "remaining_fraction": 0.20,
                            # 3h remaining out of 5h => 2h elapsed, 80% used => 40%/hr pace, 0.5h ETA (<3h => tight)
                            "reset_time": (now + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        },
                    ],
                },
                {
                    "name": "Claude and GPT models",
                    "buckets": [
                        {
                            "name": "Weekly Limit Remaining",
                            "window": "weekly",
                            "remaining_fraction": 1.0,
                            "reset_time": "1970-01-01T00:00:00Z",
                        },
                        {
                            "name": "Five Hour Limit Remaining",
                            "window": "5h",
                            "remaining_fraction": 0.0,
                            "reset_time": (now + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        },
                        {
                            "name": "Warming Bucket",
                            "window": "5h",
                            "remaining_fraction": 0.99,
                            "reset_time": (now + timedelta(hours=4, minutes=55)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        },
                    ],
                },
            ]
        }

        analytics = usage_report.compute_quota_analytics(quota_payload, now=now)
        by_key = {(q["group"], q["bucket"]): q for q in analytics}
        self.assertEqual(by_key[("Gemini Models", "Weekly Limit Remaining")]["status"], "on_track")
        self.assertAlmostEqual(by_key[("Gemini Models", "Weekly Limit Remaining")]["pace_per_unit"], 12.0, places=1)
        self.assertEqual(by_key[("Gemini Models", "Five Hour Limit Remaining")]["status"], "tight")
        self.assertAlmostEqual(by_key[("Gemini Models", "Five Hour Limit Remaining")]["eta_hours"], 0.5, places=2)
        self.assertEqual(by_key[("Claude and GPT models", "Weekly Limit Remaining")]["status"], "no_active_window")
        self.assertEqual(by_key[("Claude and GPT models", "Five Hour Limit Remaining")]["status"], "exhausted")
        self.assertEqual(by_key[("Claude and GPT models", "Warming Bucket")]["status"], "warming_up")

    def test_export_formats_csv_and_markdown(self) -> None:
        log = (
            self.gemini_dir / "antigravity" / "brain" / "conv-exp" / ".system_generated" / "logs" / "transcript.jsonl"
        )
        write_jsonl(
            log,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-29T10:00:00Z",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 400,
                    "cache_read_tokens": 600,
                    "output_tokens": 100,
                }
            ],
        )

        with mock.patch.dict(os.environ, {"ANTIGRAVITY_GEMINI_DIR": str(self.gemini_dir)}):
            with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf_csv:
                rc_csv = usage_report.main(["--all", "--format", "csv"])
            with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf_md:
                rc_md = usage_report.main(["--all", "--by-model", "--cost", "--format", "md"])
        self.assertEqual(rc_csv, 0)
        self.assertEqual(rc_md, 0)

        rows = list(csv.DictReader(io.StringIO(buf_csv.getvalue())))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["date"], "2026-11-29")
        self.assertEqual(rows[0]["new_tokens"], "500")

        md = buf_md.getvalue()
        self.assertIn("## Antigravity Token Usage", md)
        self.assertIn("### By Model", md)
        self.assertIn("### Estimated API Equivalent Cost", md)

    def test_version_parity_manifest_script_pyproject(self) -> None:
        manifest = json.loads((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))
        pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject_text, re.MULTILINE)
        self.assertIsNotNone(m)
        self.assertEqual(manifest["version"], usage_report.__version__)
        self.assertEqual(m.group(1), usage_report.__version__)

    def test_focused_subcommands_output_only_requested_section(self) -> None:
        log = (
            self.gemini_dir / "antigravity" / "brain" / "conv-sub" / ".system_generated" / "logs" / "transcript.jsonl"
        )
        write_jsonl(
            log,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-29T10:00:00Z",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 1000,
                    "cache_read_tokens": 3000,
                    "output_tokens": 200,
                    "thinking": "step",
                    "tool_calls": [{"name": "read_file"}],
                }
            ],
        )

        with mock.patch.dict(os.environ, {"ANTIGRAVITY_GEMINI_DIR": str(self.gemini_dir)}):
            with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf_m:
                rc_m = usage_report.main(["models"])
            with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf_c:
                rc_c = usage_report.main(["c"])
            with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf_t:
                rc_t = usage_report.main(["top"])
            with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf_a:
                rc_a = usage_report.main(["act"])
            with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf_f:
                rc_f = usage_report.main(["full"])
            with mock.patch("usage_report.collect_usage", side_effect=AssertionError("should skip scan")):
                with mock.patch("usage_report.fetch_live_quota", return_value=(None, "no agy")):
                    with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf_q:
                        rc_q = usage_report.main(["quota"])

        self.assertEqual([rc_m, rc_c, rc_t, rc_a, rc_f, rc_q], [0, 0, 0, 0, 0, 0])
        self.assertIn("--- By Model ---", buf_m.getvalue())
        self.assertNotIn("--- Daily Breakdown", buf_m.getvalue())

        self.assertIn("--- Estimated API Equivalent Cost", buf_c.getvalue())
        self.assertNotIn("--- By Model ---", buf_c.getvalue())

        self.assertIn("--- Top 1 Conversations ---", buf_t.getvalue())
        self.assertNotIn("--- Daily Breakdown", buf_t.getvalue())

        self.assertIn("--- Activity & Tool Calls ---", buf_a.getvalue())
        self.assertNotIn("--- By Model ---", buf_a.getvalue())

        self.assertIn("--- Live Quota Unavailable ---", buf_q.getvalue())

        full_out = buf_f.getvalue()
        self.assertIn("--- By Model ---", full_out)
        self.assertIn("--- Estimated API Equivalent Cost", full_out)
        self.assertIn("--- Activity & Tool Calls ---", full_out)
        self.assertIn("--- Daily Breakdown", full_out)

    def test_short_flags_combinable(self) -> None:
        log = (
            self.gemini_dir / "antigravity" / "brain" / "conv-short" / ".system_generated" / "logs" / "transcript.jsonl"
        )
        write_jsonl(
            log,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-29T10:00:00Z",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 500,
                    "output_tokens": 100,
                }
            ],
        )
        with mock.patch.dict(os.environ, {"ANTIGRAVITY_GEMINI_DIR": str(self.gemini_dir)}):
            with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf_mc:
                rc1 = usage_report.main(["-mc", "-d", "7"])
            with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf_aj:
                rc2 = usage_report.main(["-Aj"])
        self.assertEqual(rc1, 0)
        self.assertEqual(rc2, 0)
        self.assertIn("--- By Model ---", buf_mc.getvalue())
        self.assertIn("--- Estimated API Equivalent Cost", buf_mc.getvalue())
        parsed = json.loads(buf_aj.getvalue())
        self.assertIn("activity", parsed)

    def test_should_launch_tui_rules(self) -> None:
        parser = usage_report.build_parser()
        bare = parser.parse_args([])
        self.assertTrue(usage_report.should_launch_tui(bare, None, True, True))
        self.assertFalse(usage_report.should_launch_tui(bare, None, False, True))
        self.assertFalse(usage_report.should_launch_tui(bare, None, True, False))
        self.assertFalse(usage_report.should_launch_tui(bare, "models", True, True))
        self.assertTrue(usage_report.should_launch_tui(bare, "tui", False, False))

        no_tui = parser.parse_args(["--no-tui"])
        self.assertFalse(usage_report.should_launch_tui(no_tui, None, True, True))

        forced_tui = parser.parse_args(["--tui"])
        self.assertTrue(usage_report.should_launch_tui(forced_tui, None, False, False))

        json_args = parser.parse_args(["--tui", "--json"])
        self.assertFalse(usage_report.should_launch_tui(json_args, "tui", True, True))

        cost_flag = parser.parse_args(["-c"])
        self.assertFalse(usage_report.should_launch_tui(cost_flag, None, True, True))

    def test_render_tui_screen_all_tabs_and_scrolling(self) -> None:
        log = (
            self.gemini_dir / "antigravity" / "brain" / "conv-tui" / ".system_generated" / "logs" / "transcript.jsonl"
        )
        records = [
            {
                "type": "PLANNER_RESPONSE",
                "created_at": f"2026-11-{day:02d}T10:00:00Z",
                "model": "gemini-4-neon-high",
                "input_tokens": 100 * day,
                "cache_read_tokens": 200 * day,
                "output_tokens": 20 * day,
                "thinking": "ok",
                "tool_calls": [{"name": "read_file"}],
            }
            for day in range(1, 20)
        ]
        write_jsonl(log, records)

        report = usage_report.collect_usage(self.gemini_dir, top_conversations=20)
        table, src = usage_report.load_pricing_table(self.gemini_dir)
        cost = usage_report.estimate_costs(report["all_time"]["by_model"], table, src)
        q_analytics = [
            {
                "group": "Gemini Models",
                "bucket": "Weekly Limit Remaining",
                "window": "weekly",
                "unit": "day",
                "remaining_pct": 50.0,
                "used_pct": 50.0,
                "reset_time": "2026-12-03T10:00:00Z",
                "reset_display": "2026-12-03 13:00",
                "hours_until_reset": 72.0,
                "safe_budget_per_unit": 16.7,
                "pace_per_unit": 12.5,
                "eta_hours": 96.0,
                "status": "on_track",
            }
        ]

        # Test all 6 tabs render cleanly without ANSI escapes when use_color=False
        for idx, expected_marker in [
            (0, "Activity Heatmap"),
            (1, "--- By Model ---"),
            (2, "--- Estimated API Equivalent Cost"),
            (3, "--- Top 1 Conversations ---"),
            (4, "--- Activity & Tool Calls ---"),
            (5, "--- Live Quota Remaining"),
        ]:
            frame = usage_report.render_tui_screen(
                tab_index=idx,
                report=report,
                cost_estimate=cost,
                quota_analytics=q_analytics,
                quota_error=None,
                quota_loaded=True,
                days_limit=0,
                surface_filter=None,
                scroll_offset=0,
                width=100,
                height=28,
                use_color=False,
            )
            self.assertIn(expected_marker, frame)
            self.assertIn("Period:", frame)
            self.assertIn("Span:", frame)
            self.assertIn("[q] Quit", frame)
            if idx == 0:
                for kpi in ("Sessions", "Prompts / Turns", "Total Tokens", "Active Days", "Peak Hour", "Favorite Model"):
                    self.assertIn(kpi, frame)
                for pill in ("Today", "All", "7d", "14d", "30d"):
                    self.assertIn(pill, frame)

        # Colored frame must preserve ANSI reset cleanly on truncation
        colored_frame = usage_report.render_tui_screen(
            tab_index=0,
            report=report,
            cost_estimate=cost,
            quota_analytics=q_analytics,
            quota_error=None,
            quota_loaded=True,
            days_limit=1,
            surface_filter=None,
            scroll_offset=0,
            width=80,
            height=28,
            use_color=True,
            period_label="Today",
            heatmap_daily=report["daily"],
        )
        self.assertIn("Activity Heatmap", colored_frame)
        self.assertLessEqual(
            max(usage_report._visible_len(ln) for ln in colored_frame.split("\n")),
            80,
        )

        # Lazy quota state before load
        loading_frame = usage_report.render_tui_screen(
            tab_index=5,
            report=report,
            cost_estimate=cost,
            quota_analytics=None,
            quota_error=None,
            quota_loaded=False,
            days_limit=14,
            surface_filter="app",
            scroll_offset=0,
            width=100,
            height=20,
            use_color=False,
        )
        self.assertIn("Loading live quota", loading_frame)

        # Scroll clipping on Overview with short terminal height
        scrolled_frame = usage_report.render_tui_screen(
            tab_index=0,
            report=report,
            cost_estimate=cost,
            quota_analytics=None,
            quota_error=None,
            quota_loaded=False,
            days_limit=0,
            surface_filter=None,
            scroll_offset=10,
            width=100,
            height=14,
            use_color=False,
        )
        self.assertIn("Lines 11-", scrolled_frame)

    def test_peak_hour_active_days_streaks_and_favorite_model(self) -> None:
        log = (
            self.gemini_dir / "antigravity" / "brain" / "conv-streak" / ".system_generated" / "logs" / "transcript.jsonl"
        )
        write_jsonl(
            log,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-20T18:00:00Z",
                    "model": "gemini-4-carbon-medium",
                    "input_tokens": 100,
                    "output_tokens": 10,
                },
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-28T18:30:00Z",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 500,
                    "output_tokens": 50,
                },
                {
                    "type": "USER_INPUT",
                    "created_at": "2026-11-29T18:45:00Z",
                },
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-29T18:46:00Z",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 500,
                    "output_tokens": 50,
                },
            ],
        )
        report = usage_report.collect_usage(self.gemini_dir)
        at = report["all_time"]
        self.assertEqual(at["active_days"], 3)
        self.assertEqual(at["longest_streak_days"], 2)
        self.assertEqual(at["favorite_model"], "gemini-4-neon-high")
        expected_hour = usage_report.parse_iso_local("2026-11-29T18:45:00Z").hour
        self.assertEqual(at["peak_hour"], expected_hour)
        self.assertEqual(at["peak_hour_label"], f"{expected_hour:02d}:00")

        cur, longest = usage_report._compute_streaks(
            ["2026-11-25", "2026-11-28", "2026-11-29", "2026-11-30"],
            today=datetime(2026, 11, 30, 12, 0),
        )
        self.assertEqual((cur, longest), (3, 3))

    def test_cost_estimate_reports_priced_span_and_unpriced_tokens(self) -> None:
        log = (
            self.gemini_dir / "antigravity" / "brain" / "conv-cspan" / ".system_generated" / "logs" / "transcript.jsonl"
        )
        write_jsonl(
            log,
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-10-05T10:00:00Z",
                    "input_tokens": 500_000,
                    "output_tokens": 50_000,
                },
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-22T10:00:00Z",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 1_000_000,
                    "output_tokens": 100_000,
                },
            ],
        )
        report = usage_report.collect_usage(self.gemini_dir)
        table, src = usage_report.load_pricing_table(self.gemini_dir)
        est = usage_report.estimate_costs(report["all_time"]["by_model"], table, src)
        self.assertEqual(est["priced_first_date"], "2026-11-22")
        self.assertEqual(est["priced_last_date"], "2026-11-22")
        self.assertEqual(est["unpriced_new_tokens"], 550_000)

        rendered = "\n".join(usage_report._render_cost_lines(est))
        self.assertIn("Priced Span    : 2026-11-22 -> 2026-11-22", rendered)
        self.assertIn("550.0K new tokens", rendered)

        md = usage_report.format_markdown(report, days_limit=0, cost_estimate=est)
        self.assertIn("**Priced Span:** `2026-11-22` -> `2026-11-22`", md)
        self.assertIn("550.0K new tokens", md)

    def test_tui_periods_order_and_span_resolution(self) -> None:
        self.assertEqual(
            [lbl for lbl, _ in usage_report.TUI_PERIODS],
            ["Today", "All", "7d", "14d", "30d"],
        )
        ref = datetime(2026, 11, 30, 15, 0)
        self.assertEqual(usage_report._period_to_since_until(1, today=ref), ("2026-11-30", "2026-11-30"))
        self.assertEqual(usage_report._period_to_since_until(0, today=ref), (None, None))
        self.assertEqual(usage_report._period_to_since_until(7, today=ref), ("2026-11-24", "2026-11-30"))
        self.assertEqual(usage_report._period_to_since_until(14, today=ref), ("2026-11-17", "2026-11-30"))
        self.assertEqual(usage_report._period_to_since_until(30, today=ref), ("2026-11-01", "2026-11-30"))

    def test_read_tui_key_pgup_does_not_block_on_incomplete_sequence(self) -> None:
        fake_stdin = mock.MagicMock()
        fake_stdin.fileno.return_value = 0
        fake_stdin.read.side_effect = ["\x1b", "[", "5"]
        fake_termios = mock.MagicMock()
        fake_tty = mock.MagicMock()
        with mock.patch.object(usage_report.os, "name", "posix"):
            with mock.patch.dict(sys.modules, {"termios": fake_termios, "tty": fake_tty}):
                with mock.patch("sys.stdin", fake_stdin):
                    with mock.patch(
                        "select.select",
                        side_effect=[([0], [], []), ([0], [], []), ([], [], [])],
                    ):
                        key = usage_report._read_tui_key()
        self.assertEqual(key, "PGUP")
        self.assertEqual(fake_stdin.read.call_count, 3)


class _CaptureIO:
    def __init__(self) -> None:
        self._chunks: list[str] = []

    def write(self, text: str) -> int:
        self._chunks.append(text)
        return len(text)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False

    def getvalue(self) -> str:
        return "".join(self._chunks)


if __name__ == "__main__":
    unittest.main()
