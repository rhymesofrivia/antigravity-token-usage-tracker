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
        app_full = (
            self.gemini_dir
            / "antigravity"
            / "brain"
            / "conv-1"
            / ".system_generated"
            / "logs"
            / "transcript_full.jsonl"
        )
        # Compact fallback should be ignored when transcript_full.jsonl exists
        app_compact = app_full.with_name("transcript.jsonl")
        write_jsonl(
            app_full,
            [
                {"type": "USER_INPUT", "created_at": "2026-11-28T10:00:00Z"},
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-11-28T10:00:05Z",
                    "input_tokens": 1000,
                    "cache_read_tokens": 4000,
                    "output_tokens": 250,
                },
            ],
        )
        write_jsonl(
            app_compact,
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
            [{"input_tokens": 50, "output_tokens": 5, "created_at": "2026-11-29T08:00:00Z"}],
        )
        with mock.patch.dict(os.environ, {"ANTIGRAVITY_GEMINI_DIR": str(self.gemini_dir)}):
            with mock.patch("sys.stdout", new_callable=lambda: _CaptureIO()) as buf:
                rc = usage_report.main(["--all", "--json"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["all_time"]["new_tokens"], 55)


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
