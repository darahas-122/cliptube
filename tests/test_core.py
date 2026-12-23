"""Unit tests for ClipTube timestamp parsing and YouTube URL validation."""

from __future__ import annotations

import unittest

from backend.clipper import (
    ClipError,
    _build_format_selector,
    extract_youtube_id_and_start,
    sanitize_filename,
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


if __name__ == "__main__":
    unittest.main()
