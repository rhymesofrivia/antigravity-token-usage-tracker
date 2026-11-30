"""Unit tests for usage_report.py across platforms."""

from __future__ import annotations

import json
import os
from pathlib import Path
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

    def test_v1_cache_is_invalidated_and_rebuilt_as_v2(self) -> None:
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
        stale_v1 = {
            "version": 1,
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
        cache_path.write_text(json.dumps(stale_v1), encoding="utf-8")

        report = usage_report.collect_usage(self.gemini_dir)
        self.assertEqual(report["all_time"]["new_tokens"], 100)
        self.assertIn("gemini-4-neon-high", report["all_time"]["by_model"])
        rebuilt = json.loads(cache_path.read_text(encoding="utf-8"))
        self.assertEqual(rebuilt["version"], usage_report.CACHE_VERSION)

    def test_plugin_version_matches_script(self) -> None:
        manifest = json.loads((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], usage_report.__version__)


class _CaptureIO:
    def __init__(self) -> None:
        self._chunks: list[str] = []

    def write(self, text: str) -> int:
        self._chunks.append(text)
        return len(text)

    def flush(self) -> None:
        pass

    def getvalue(self) -> str:
        return "".join(self._chunks)


if __name__ == "__main__":
    unittest.main()
