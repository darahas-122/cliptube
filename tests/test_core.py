"""Unit tests for ClipTube timestamp parsing, URL validation, error handling, and job manager."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.clipper import (
    ClipError,
    ClipJob,
    ClipJobManager,
    _build_format_selector,
    _friendly_yt_error,
    extract_youtube_id_and_start,
    get_tool_diagnostics,
    sanitize_filename,
)
from backend.main import (
    ValidateTimestampRequest,
    _normalize_session_id,
    health_check,
    validate_timestamp,
)
from backend.timestamps import (
    format_ffmpeg_time,
    format_filename_tag,
    format_timestamp,
    parse_timestamp,
)


class TestTimestamps(unittest.TestCase):
    def test_parse_formats(self) -> None:
        self.assertEqual(parse_timestamp("90"), 90.0)
        self.assertEqual(parse_timestamp("90.5"), 90.5)
        self.assertEqual(parse_timestamp("01:30"), 90.0)
        self.assertEqual(parse_timestamp("01:02:03.5"), 3723.5)
        self.assertEqual(parse_timestamp("1m30s"), 90.0)
        self.assertEqual(parse_timestamp("2h1m5s"), 7265.0)
        self.assertEqual(parse_timestamp(45), 45.0)

    def test_invalid_timestamps(self) -> None:
        for bad in ("", "-5", "1:65", "1:2:3:4", "abc"):
            with self.assertRaises(ValueError):
                parse_timestamp(bad)

    def test_formatting(self) -> None:
        self.assertEqual(format_timestamp(75), "01:15")
        self.assertEqual(format_timestamp(3723), "01:02:03")
        self.assertEqual(format_ffmpeg_time(75.25), "00:01:15.250")
        self.assertEqual(format_filename_tag(75), "01m15s")
        self.assertEqual(format_filename_tag(3723), "1h02m03s")


class TestClipperHelpers(unittest.TestCase):
    def test_extract_youtube_urls(self) -> None:
        self.assertEqual(
            extract_youtube_id_and_start("https://www.youtube.com/watch?v=jNQXAC9IVRw&t=1m5s"),
            ("jNQXAC9IVRw", 65.0),
        )
        self.assertEqual(
            extract_youtube_id_and_start("https://youtu.be/jNQXAC9IVRw?t=12"),
            ("jNQXAC9IVRw", 12.0),
        )
        self.assertEqual(
            extract_youtube_id_and_start("https://www.youtube.com/shorts/jNQXAC9IVRw"),
            ("jNQXAC9IVRw", None),
        )
        self.assertEqual(
            extract_youtube_id_and_start("https://music.youtube.com/watch?v=jNQXAC9IVRw"),
            ("jNQXAC9IVRw", None),
        )

    def test_rejects_non_youtube_urls(self) -> None:
        for url in (
            "https://example.com/watch?v=jNQXAC9IVRw",
            "http://127.0.0.1:8000/api/health",
            "https://youtube.com.evil.com/watch?v=jNQXAC9IVRw",
            "not a url",
        ):
            with self.assertRaises(ClipError):
                extract_youtube_id_and_start(url)

    def test_sanitize_filename(self) -> None:
        self.assertEqual(sanitize_filename("Hello: World / Test?!"), "Hello_World_Test")
        self.assertEqual(sanitize_filename("   "), "youtube_clip")

    def test_mp4_selector_prefers_h264(self) -> None:
        selector = _build_format_selector("mp4", "720p")
        self.assertIn("vcodec^=avc1", selector)
        self.assertIn("height<=720", selector)
        self.assertLess(selector.index("vcodec^=avc1"), selector.index("best[height<=720][ext=mp4]"))

    def test_friendly_yt_error_no_false_age_match(self) -> None:
        false_positives = [
            "ERROR: [youtube] abc12345678: Unable to download webpage: timed out",
            "ERROR: Unexpected message from server",
            "ERROR: Could not fetch thumbnail image",
            "ERROR: Disk usage limit reached",
            "ERROR: Failed at stage 2",
        ]
        for msg in false_positives:
            result = _friendly_yt_error(Exception(msg))
            self.assertNotIn("age verification", result.lower(), f"False match for: {msg}")

        self.assertIn(
            "age verification",
            _friendly_yt_error(Exception("Sign in to confirm your age")).lower(),
        )
        self.assertIn(
            "age verification",
            _friendly_yt_error(Exception("ERROR: This video is age-restricted")).lower(),
        )
        self.assertIn(
            "drm-protected",
            _friendly_yt_error(Exception("ERROR: This video is DRM protected")).lower(),
        )
        self.assertIn(
            "private",
            _friendly_yt_error(Exception("ERROR: Private video")).lower(),
        )
        with patch.dict(os.environ, {"RENDER": "true"}, clear=False):
            cloud_msg = _friendly_yt_error(Exception("ERROR: [youtube] abc: Video unavailable"))
            self.assertIn("cloud server", cloud_msg.lower())
            bot_msg = _friendly_yt_error(Exception("Sign in to confirm you're not a bot"))
            self.assertIn("cloud server", bot_msg.lower())
        env_local = {k: v for k, v in os.environ.items() if k not in ("RENDER", "RAILWAY_ENVIRONMENT", "FLY_APP_NAME")}
        with patch.dict(os.environ, env_local, clear=True):
            local_msg = _friendly_yt_error(Exception("ERROR: [youtube] abc: Video unavailable"))
            self.assertIn("unavailable or has been removed", local_msg.lower())

    def test_tool_diagnostics_reports_ffmpeg_version(self) -> None:
        diag = get_tool_diagnostics()
        self.assertTrue(diag["yt_dlp_ready"])
        if diag["ffmpeg_ready"]:
            self.assertTrue(diag["ffmpeg_version"])


class TestJobManager(unittest.TestCase):
    def test_cleanup_orphaned_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stale = root / "stale_job_dir"
            fresh = root / "fresh_job_dir"
            stale.mkdir()
            fresh.mkdir()
            old_ts = time.time() - 10_000
            os.utime(stale, (old_ts, old_ts))

            mgr = ClipJobManager(root)
            removed = mgr.cleanup_orphaned_dirs(max_age_seconds=3600)
            self.assertEqual(removed, 1)
            self.assertFalse(stale.exists())
            self.assertTrue(fresh.exists())

    def test_session_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = ClipJobManager(Path(tmp))
            job_a = ClipJob(
                job_id="aaaaaaaaaaaa",
                url="https://www.youtube.com/watch?v=jNQXAC9IVRw",
                video_id="jNQXAC9IVRw",
                start_seconds=0.0,
                end_seconds=5.0,
                output_format="mp4",
                quality="best",
                cut_mode="accurate",
                session_id="session_alpha",
            )
            job_b = ClipJob(
                job_id="bbbbbbbbbbbb",
                url="https://www.youtube.com/watch?v=jNQXAC9IVRw",
                video_id="jNQXAC9IVRw",
                start_seconds=5.0,
                end_seconds=10.0,
                output_format="mp3",
                quality="best",
                cut_mode="accurate",
                session_id="session_beta",
            )
            mgr._jobs[job_a.job_id] = job_a
            mgr._jobs[job_b.job_id] = job_b

            # Scoped list sees only own jobs
            self.assertEqual([j["job_id"] for j in mgr.list_jobs("session_alpha")], ["aaaaaaaaaaaa"])
            self.assertEqual([j["job_id"] for j in mgr.list_jobs("session_beta")], ["bbbbbbbbbbbb"])
            # Unscoped (local) sees both
            self.assertEqual(len(mgr.list_jobs(None)), 2)

            # Cross-session get/cancel/delete denied
            self.assertIsNone(mgr.get_job("bbbbbbbbbbbb", session_id="session_alpha"))
            self.assertFalse(mgr.cancel_job("bbbbbbbbbbbb", session_id="session_alpha"))
            self.assertFalse(mgr.delete_job("bbbbbbbbbbbb", session_id="session_alpha"))
            # Own-session delete succeeds
            self.assertTrue(mgr.delete_job("aaaaaaaaaaaa", session_id="session_alpha"))
            self.assertIsNone(mgr.get_job("aaaaaaaaaaaa"))


class TestApiAndRepoHygiene(unittest.TestCase):
    def test_validate_timestamp_endpoint(self) -> None:
        self.assertEqual(validate_timestamp(ValidateTimestampRequest(value="01:30")), {"valid": True, "seconds": 90.0})
        res = validate_timestamp(ValidateTimestampRequest(value="bad"))
        self.assertFalse(res["valid"])
        self.assertIn("error", res)

    def test_normalize_session_id(self) -> None:
        self.assertEqual(_normalize_session_id("abc12345_XYZ-9"), "abc12345_XYZ-9")
        self.assertIsNone(_normalize_session_id("short"))
        self.assertIsNone(_normalize_session_id("../evil"))
        self.assertIsNone(_normalize_session_id(None))

    def test_health_environment_flag(self) -> None:
        with patch.dict(os.environ, {"RENDER": "true"}, clear=False):
            self.assertEqual(health_check()["environment"], "cloud")
        env_clean = {k: v for k, v in os.environ.items() if k not in ("RENDER", "RAILWAY_ENVIRONMENT", "FLY_APP_NAME")}
        with patch.dict(os.environ, env_clean, clear=True):
            self.assertEqual(health_check()["environment"], "local")

    def test_readme_has_no_conflict_markers(self) -> None:
        readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
        for marker in ("<<<<<<<", "=======", ">>>>>>>"):
            self.assertNotIn(marker, readme)


if __name__ == "__main__":
    unittest.main()
