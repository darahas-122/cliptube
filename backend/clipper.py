"""YouTube URL validation, metadata extraction, and timestamp clip generation."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

import yt_dlp
from yt_dlp.utils import DownloadError, download_range_func

from .timestamps import format_ffmpeg_time, format_filename_tag, parse_timestamp

ALLOWED_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")
_AGE_ERROR_RE = re.compile(
    r"\b(?:sign in|confirm your age|age[- ]?(?:restrict|verif|gate)\w*|cookies)\b",
    re.IGNORECASE,
)
MAX_CLIP_DURATION_SECONDS = 3600  # 1 hour safety limit per clip
CLIP_TTL_SECONDS = 2 * 3600  # Auto-delete files after 2 hours
MAX_CONCURRENT_JOBS = 2  # Prevent OOM on small containers / free-tier hosting

_ffmpeg_version_cache: dict[str, str] = {}


class ClipCancelled(Exception):
    """Raised when a user cancels an active clip job."""


class ClipError(Exception):
    """User-facing error during metadata lookup or clipping."""


def _ensure_on_path(bin_dir: str) -> None:
    current = os.environ.get("PATH", "")
    parts = [p for p in current.split(os.pathsep) if p]
    if bin_dir not in parts:
        os.environ["PATH"] = bin_dir + os.pathsep + current


def find_ffmpeg_executable() -> str | None:
    """Locate ffmpeg on PATH or via imageio-ffmpeg (aliased as ffmpeg.exe for yt-dlp)."""
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            src = Path(exe)
            # yt-dlp expects the binary filename to literally be ffmpeg(.exe)
            if src.stem.lower() == "ffmpeg":
                _ensure_on_path(str(src.parent))
                return str(src)
            bin_dir = Path(__file__).resolve().parent.parent / ".bin"
            bin_dir.mkdir(parents=True, exist_ok=True)
            alias = bin_dir / ("ffmpeg.exe" if src.suffix.lower() == ".exe" else "ffmpeg")
            if not alias.is_file() or alias.stat().st_size != src.stat().st_size:
                shutil.copy2(src, alias)
            _ensure_on_path(str(bin_dir))
            return str(alias)
    except Exception:
        pass
    return None


def get_tool_diagnostics() -> dict[str, Any]:
    """Return versions and readiness status of yt-dlp and ffmpeg."""
    ffmpeg_path = find_ffmpeg_executable()
    ffmpeg_version = None
    if ffmpeg_path:
        cached = _ffmpeg_version_cache.get(ffmpeg_path)
        if cached:
            ffmpeg_version = cached
        else:
            try:
                proc = subprocess.run(
                    [ffmpeg_path, "-version"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
                first_line = next((ln.strip() for ln in combined.splitlines() if ln.strip()), None)
                if first_line:
                    ffmpeg_version = first_line
                    _ffmpeg_version_cache[ffmpeg_path] = first_line
            except Exception:
                ffmpeg_version = "Available"

    return {
        "yt_dlp_ready": True,
        "yt_dlp_version": yt_dlp.version.__version__,
        "ffmpeg_ready": bool(ffmpeg_path),
        "ffmpeg_version": ffmpeg_version,
        "ffmpeg_path": ffmpeg_path,
        "node_available": bool(shutil.which("node")),
    }


def _probe_video_codec(ffmpeg_path: str, file_path: Path) -> str | None:
    """Return a short lowercase video codec token (e.g. 'h264', 'av1', 'vp9') from ffmpeg -i."""
    try:
        proc = subprocess.run(
            [ffmpeg_path, "-hide_banner", "-i", str(file_path)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        match = re.search(r"Video:\s*([A-Za-z0-9_]+)", proc.stderr or "")
        return match.group(1).lower() if match else None
    except Exception:
        return None


def extract_youtube_id_and_start(raw_url: str) -> tuple[str, float | None]:
    """Validate a YouTube URL and return (video_id, optional_start_seconds)."""
    url = (raw_url or "").strip()
    if not url:
        raise ClipError("Please paste a YouTube URL.")

    # Allow bare URL without scheme only for known YouTube domains
    if not url.lower().startswith(("http://", "https://")):
        if url.lower().startswith(
            ("youtube.com/", "www.youtube.com/", "m.youtube.com/", "youtu.be/", "music.youtube.com/")
        ):
            url = "https://" + url
        else:
            raise ClipError("Please enter a valid YouTube URL (e.g. https://www.youtube.com/watch?v=...).")

    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in ALLOWED_YOUTUBE_HOSTS:
        raise ClipError("Only YouTube links (youtube.com, youtu.be, shorts, music) are supported.")

    query = parse_qs(parsed.query)
    path_parts = [p for p in parsed.path.split("/") if p]
    video_id: str | None = None

    if host in ("youtu.be", "www.youtu.be"):
        if path_parts:
            video_id = path_parts[0]
    elif parsed.path == "/watch":
        v_list = query.get("v")
        if v_list:
            video_id = v_list[0]
    elif len(path_parts) >= 2 and path_parts[0] in ("shorts", "embed", "live", "v"):
        video_id = path_parts[1]

    if not video_id or not _VIDEO_ID_RE.fullmatch(video_id):
        raise ClipError("Could not find a valid 11-character YouTube video ID in that URL.")

    initial_start: float | None = None
    for param in ("t", "start"):
        if param in query and query[param]:
            try:
                initial_start = parse_timestamp(query[param][0])
                break
            except ValueError:
                pass

    return video_id, initial_start


def canonical_youtube_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def sanitize_filename(title: str, max_len: int = 80) -> str:
    cleaned = _SAFE_NAME_RE.sub("", title or "youtube_clip").strip(" ._")
    cleaned = re.sub(r"\s+", "_", cleaned)
    if not cleaned:
        cleaned = "youtube_clip"
    return cleaned[:max_len].rstrip("._-") or "youtube_clip"


def _is_cloud_env() -> bool:
    return bool(os.getenv("RENDER") or os.getenv("RAILWAY_ENVIRONMENT") or os.getenv("FLY_APP_NAME"))


def _friendly_yt_error(exc: Exception) -> str:
    msg = str(exc)
    lower = msg.lower()
    if "not a bot" in lower or ("sign in" in lower and "bot" in lower):
        if _is_cloud_env():
            return (
                "YouTube restricted this request from the cloud server IP. "
                "The video is likely still public — run ClipTube locally with .\\start.ps1 for reliable clipping."
            )
        return "YouTube asked for bot verification on this request. Please wait a bit and try again."
    if "drm" in lower:
        return "This video is DRM-protected and cannot be downloaded."
    if "private video" in lower:
        return "This video is private and cannot be accessed."
    if _AGE_ERROR_RE.search(msg):
        return "This video requires sign-in or age verification, which is not supported."
    if "not available in your country" in lower or "geo" in lower:
        return "This video is geo-restricted in your region."
    if "video unavailable" in lower or "removed" in lower:
        if _is_cloud_env():
            return (
                "YouTube reported this video unavailable from the cloud server IP. "
                "If it plays fine in your browser, YouTube is restricting datacenter requests — run ClipTube locally with .\\start.ps1."
            )
        return "This video is unavailable or has been removed."
    if "requested format is not available" in lower:
        return "The requested quality/format is not available for this video. Try 'Best' or another format."
    if "live event" in lower:
        return "Upcoming or active live streams cannot be clipped until the broadcast ends."
    # Strip verbose yt-dlp ERROR prefix
    msg = re.sub(r"^ERROR:\s*(\[[^\]]+\]\s*[^:]+:\s*)?", "", msg).strip()
    return msg or "Unable to process this video."


def _base_ydl_opts() -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 20,
        "retries": 3,
        "fragment_retries": 3,
    }
    ffmpeg_path = find_ffmpeg_executable()
    if ffmpeg_path:
        opts["ffmpeg_location"] = ffmpeg_path
    deno_path = shutil.which("deno")
    node_path = shutil.which("node")
    if deno_path:
        opts["js_runtimes"] = {"deno": {"path": deno_path}}
    elif node_path:
        opts["js_runtimes"] = {"node": {"path": node_path}}
    return opts


def fetch_video_info(raw_url: str) -> dict[str, Any]:
    """Fetch metadata, thumbnail, available qualities, and chapters for a YouTube video."""
    video_id, initial_start = extract_youtube_id_and_start(raw_url)
    url = canonical_youtube_url(video_id)

    opts = _base_ydl_opts()
    opts["skip_download"] = True

    info = None
    last_exc: Exception | None = None
    for attempt in range(2):
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
            break
        except DownloadError as exc:
            last_exc = exc
            msg_l = str(exc).lower()
            # Retry once only on transient network timeouts/connection resets
            is_transient = any(
                tok in msg_l for tok in ("timed out", "connection reset", "temporary failure", "read timeout", "urlopen error")
            )
            if attempt == 0 and is_transient:
                time.sleep(0.8)
                continue
            raise ClipError(_friendly_yt_error(exc)) from exc
        except Exception as exc:
            last_exc = exc
            raise ClipError(_friendly_yt_error(exc)) from exc

    if not info and last_exc:
        raise ClipError(_friendly_yt_error(last_exc)) from last_exc

    if not info:
        raise ClipError("Could not retrieve video metadata.")

    if info.get("is_live"):
        raise ClipError("This video is currently live. Wait until the stream ends before clipping.")

    formats = info.get("formats") or []
    if any(fmt.get("has_drm") for fmt in formats):
        # Only reject if ALL playable video/audio formats are DRM-protected
        non_drm = [f for f in formats if not f.get("has_drm") and f.get("vcodec") != "none"]
        if not non_drm:
            raise ClipError("This video is DRM-protected and cannot be downloaded.")

    heights: set[int] = set()
    for fmt in formats:
        if fmt.get("has_drm"):
            continue
        h = fmt.get("height")
        vcodec = fmt.get("vcodec")
        if isinstance(h, int) and h >= 144 and vcodec and vcodec != "none":
            heights.add(h)

    standard_heights = [2160, 1440, 1080, 720, 480, 360, 240]
    available_qualities = [h for h in standard_heights if any(ah >= h for ah in heights)]
    if not available_qualities and heights:
        available_qualities = sorted(heights, reverse=True)

    duration = float(info.get("duration") or 0)
    chapters_raw = info.get("chapters") or []
    chapters = []
    for ch in chapters_raw[:60]:
        s = ch.get("start_time")
        e = ch.get("end_time")
        if s is None or e is None:
            continue
        chapters.append(
            {
                "title": str(ch.get("title") or "Chapter").strip()[:80],
                "start": round(float(s), 2),
                "end": round(float(e), 2),
            }
        )

    thumbnail = info.get("thumbnail") or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"

    return {
        "video_id": video_id,
        "url": url,
        "title": str(info.get("title") or "Untitled video"),
        "channel": str(info.get("channel") or info.get("uploader") or "Unknown channel"),
        "duration": round(duration, 3),
        "thumbnail": thumbnail,
        "view_count": info.get("view_count"),
        "upload_date": info.get("upload_date"),
        "available_qualities": available_qualities,
        "chapters": chapters,
        "playable_in_embed": bool(info.get("playable_in_embed", True)),
        "initial_start": initial_start if (initial_start is not None and (duration == 0 or initial_start < duration)) else None,
    }


def _build_format_selector(output_format: str, quality: str) -> str:
    """Return a yt-dlp format selector string."""
    max_h: int | None = None
    if quality and quality != "best":
        try:
            max_h = int(quality.lower().rstrip("p"))
        except ValueError:
            max_h = None

    if output_format in ("mp3", "m4a"):
        if output_format == "m4a":
            return "bestaudio[ext=m4a]/bestaudio/best"
        return "bestaudio/best"

    if output_format == "webm":
        if max_h:
            return f"bestvideo[height<={max_h}][ext=webm]+bestaudio[ext=webm]/bestvideo[height<={max_h}]+bestaudio/best[height<={max_h}]/best"
        return "bestvideo[ext=webm]+bestaudio[ext=webm]/bestvideo+bestaudio/best"

    # Default MP4 — strictly prefer H.264 (avc1) + AAC (mp4a) so clips play on
    # Windows Media Player, Photos, QuickTime, phones, and browsers without needing
    # the AV1 extension. Falls back to other codecs only if H.264 is unavailable.
    if max_h:
        return (
            f"bestvideo[height<={max_h}][vcodec^=avc1][ext=mp4]+bestaudio[acodec^=mp4a][ext=m4a]/"
            f"bestvideo[height<={max_h}][vcodec^=avc1]+bestaudio[ext=m4a]/"
            f"bestvideo[height<={max_h}][vcodec^=avc1]+bestaudio/"
            f"best[height<={max_h}][vcodec^=avc1][ext=mp4]/"
            f"bestvideo[height<={max_h}][ext=mp4]+bestaudio[ext=m4a]/"
            f"bestvideo[height<={max_h}]+bestaudio/"
            f"best[height<={max_h}][ext=mp4]/best[height<={max_h}]/best"
        )
    return (
        "bestvideo[vcodec^=avc1][ext=mp4]+bestaudio[acodec^=mp4a][ext=m4a]/"
        "bestvideo[vcodec^=avc1]+bestaudio[ext=m4a]/"
        "bestvideo[vcodec^=avc1]+bestaudio/"
        "best[vcodec^=avc1][ext=mp4]/"
        "bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
        "bestvideo+bestaudio/"
        "best[ext=mp4]/best"
    )


def _find_output_file(job_dir: Path, preferred_ext: str) -> Path | None:
    files = [
        p
        for p in job_dir.iterdir()
        if p.is_file() and not p.name.endswith((".part", ".ytdl", ".temp")) and p.stat().st_size > 0
    ]
    if not files:
        return None
    matching = [p for p in files if p.suffix.lower() == f".{preferred_ext.lower()}"]
    target = matching if matching else files
    target.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return target[0]


def _ffmpeg_trim_and_encode(
    ffmpeg_path: str,
    src_path: Path,
    dst_path: Path,
    start_s: float | None,
    end_s: float | None,
    output_format: str,
    accurate: bool,
    cancel_event: threading.Event,
) -> None:
    """Trim/re-encode a local media file with FFmpeg cleanly."""
    cmd = [ffmpeg_path, "-y", "-hide_banner", "-loglevel", "error"]
    if start_s is not None and start_s > 0:
        cmd.extend(["-ss", format_ffmpeg_time(start_s)])
    cmd.extend(["-i", str(src_path)])
    if end_s is not None:
        duration = end_s - (start_s or 0.0)
        if duration > 0:
            cmd.extend(["-t", format_ffmpeg_time(duration)])

    if output_format == "mp3":
        cmd.extend(["-vn", "-c:a", "libmp3lame", "-b:a", "192k"])
    elif output_format == "m4a":
        cmd.extend(["-vn", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"])
    elif output_format == "webm":
        if accurate:
            cmd.extend(["-c:v", "libvpx-vp9", "-crf", "30", "-b:v", "0", "-c:a", "libopus", "-b:a", "128k"])
        else:
            cmd.extend(["-c", "copy"])
    else:
        # MP4
        if accurate:
            cmd.extend(
                [
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "22",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "160k",
                    "-movflags",
                    "+faststart",
                ]
            )
        else:
            cmd.extend(["-c", "copy", "-movflags", "+faststart"])

    cmd.append(str(dst_path))

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        while proc.poll() is None:
            if cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise ClipCancelled("Clip job was cancelled.")
            time.sleep(0.15)
        _, stderr = proc.communicate()
        if proc.returncode != 0:
            raise ClipError(f"FFmpeg processing failed: {(stderr or '').strip() or 'Unknown error'}")
    except Exception:
        if proc.poll() is None:
            proc.kill()
        raise


@dataclass
class ClipJob:
    job_id: str
    url: str
    video_id: str
    start_seconds: float
    end_seconds: float
    output_format: str
    quality: str
    cut_mode: str
    status: str = "queued"  # queued | fetching | downloading | processing | done | error | cancelled
    stage_label: str = "Preparing clip job..."
    percent: float = 0.0
    speed: str | None = None
    eta: str | None = None
    error: str | None = None
    title: str | None = None
    filename: str | None = None
    file_path: Path | None = None
    file_size: int | None = None
    clip_duration: float = 0.0
    codec_warning: str | None = None
    session_id: str | None = None
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "video_id": self.video_id,
            "url": self.url,
            "title": self.title,
            "start_seconds": self.start_seconds,
            "end_seconds": self.end_seconds,
            "clip_duration": round(self.end_seconds - self.start_seconds, 3),
            "output_format": self.output_format,
            "quality": self.quality,
            "cut_mode": self.cut_mode,
            "status": self.status,
            "stage_label": self.stage_label,
            "percent": round(min(100.0, max(0.0, self.percent)), 1),
            "speed": self.speed,
            "eta": self.eta,
            "error": self.error,
            "codec_warning": self.codec_warning,
            "filename": self.filename,
            "file_size": self.file_size,
            "download_url": f"/api/download/{self.job_id}" if self.status == "done" and self.file_path else None,
            "stream_url": f"/api/stream/{self.job_id}" if self.status == "done" and self.file_path else None,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
        }


class ClipJobManager:
    """Thread-safe manager for background clipping jobs and temporary files."""

    def __init__(self, downloads_root: Path, max_concurrent_jobs: int = MAX_CONCURRENT_JOBS) -> None:
        self.downloads_root = downloads_root
        self.downloads_root.mkdir(parents=True, exist_ok=True)
        self._jobs: dict[str, ClipJob] = {}
        self._lock = threading.Lock()
        self._semaphore = threading.Semaphore(max(1, max_concurrent_jobs))

    def cleanup_orphaned_dirs(self, max_age_seconds: int = CLIP_TTL_SECONDS) -> int:
        """Delete stale folders in downloads_root that are not tracked by an active job."""
        now = time.time()
        root = self.downloads_root.resolve()
        removed = 0
        if not root.is_dir():
            return 0
        with self._lock:
            tracked = set(self._jobs.keys())
        for child in root.iterdir():
            if not child.is_dir() or child.name in tracked:
                continue
            try:
                resolved = child.resolve()
                if resolved.parent != root:
                    continue
                age = now - child.stat().st_mtime
                if age >= max_age_seconds:
                    shutil.rmtree(resolved, ignore_errors=True)
                    removed += 1
            except OSError:
                continue
        return removed

    def cleanup_expired(self, max_age_seconds: int = CLIP_TTL_SECONDS) -> None:
        now = time.time()
        expired_ids: list[str] = []
        with self._lock:
            for jid, job in self._jobs.items():
                if job.finished_at and (now - job.finished_at) > max_age_seconds:
                    expired_ids.append(jid)
            for jid in expired_ids:
                job = self._jobs.pop(jid, None)
                if job:
                    self._remove_job_dir(jid)
        self.cleanup_orphaned_dirs(max_age_seconds=max_age_seconds)

    def _remove_job_dir(self, job_id: str) -> None:
        target = (self.downloads_root / job_id).resolve()
        if target.parent == self.downloads_root.resolve() and target.exists():
            shutil.rmtree(target, ignore_errors=True)

    def create_job(
        self,
        raw_url: str,
        start_raw: str | float | int,
        end_raw: str | float | int,
        output_format: str = "mp4",
        quality: str = "best",
        cut_mode: str = "accurate",
        known_title: str | None = None,
        session_id: str | None = None,
    ) -> ClipJob:
        self.cleanup_expired()

        video_id, _ = extract_youtube_id_and_start(raw_url)
        url = canonical_youtube_url(video_id)

        try:
            start_s = parse_timestamp(start_raw)
        except ValueError as exc:
            raise ClipError(f"Start time error: {exc}") from exc
        try:
            end_s = parse_timestamp(end_raw)
        except ValueError as exc:
            raise ClipError(f"End time error: {exc}") from exc

        if end_s <= start_s:
            raise ClipError("End timestamp must be greater than start timestamp.")

        clip_len = end_s - start_s
        if clip_len < 0.5:
            raise ClipError("Clip length must be at least 0.5 seconds.")
        if clip_len > MAX_CLIP_DURATION_SECONDS:
            raise ClipError("Clip length exceeds the 60-minute limit. Please select a shorter range.")

        fmt = (output_format or "mp4").lower().strip()
        if fmt not in ("mp4", "webm", "mp3", "m4a"):
            raise ClipError("Unsupported output format. Choose MP4, WebM, MP3, or M4A.")

        mode = (cut_mode or "accurate").lower().strip()
        if mode not in ("accurate", "fast"):
            mode = "accurate"

        if not find_ffmpeg_executable():
            raise ClipError("FFmpeg is not available on this machine. Install FFmpeg or imageio-ffmpeg to clip videos.")

        job_id = uuid.uuid4().hex[:12]
        job = ClipJob(
            job_id=job_id,
            url=url,
            video_id=video_id,
            start_seconds=start_s,
            end_seconds=end_s,
            output_format=fmt,
            quality=quality or "best",
            cut_mode=mode,
            title=known_title,
            clip_duration=clip_len,
            session_id=session_id,
        )

        with self._lock:
            self._jobs[job_id] = job

        worker = threading.Thread(target=self._run_job, args=(job,), daemon=True)
        worker.start()
        return job

    def _matches_session(self, job: ClipJob, session_id: str | None) -> bool:
        if session_id is None:
            return True
        return job.session_id == session_id

    def get_job(self, job_id: str, session_id: str | None = None) -> ClipJob | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or not self._matches_session(job, session_id):
                return None
            return job

    def list_jobs(self, session_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            jobs = [j for j in self._jobs.values() if self._matches_session(j, session_id)]
            jobs.sort(key=lambda j: j.created_at, reverse=True)
            return [j.to_dict() for j in jobs[:25]]

    def cancel_job(self, job_id: str, session_id: str | None = None) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or not self._matches_session(job, session_id):
                return False
            if job.status in ("done", "error", "cancelled"):
                return False
            job.cancel_event.set()
            job.status = "cancelled"
            job.stage_label = "Cancelling..."
            return True

    def delete_job(self, job_id: str, session_id: str | None = None) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or not self._matches_session(job, session_id):
                return False
            self._jobs.pop(job_id, None)
            job.cancel_event.set()
        self._remove_job_dir(job_id)
        return True

    def _run_job(self, job: ClipJob) -> None:
        with self._lock:
            job.stage_label = "Waiting for an available worker..."
        acquired = False
        try:
            while not acquired:
                if job.cancel_event.is_set():
                    with self._lock:
                        job.status = "cancelled"
                        job.stage_label = "Cancelled"
                        job.error = "Clip cancelled."
                        job.finished_at = time.time()
                    return
                acquired = self._semaphore.acquire(timeout=0.25)
            self._execute_job(job)
        finally:
            if acquired:
                self._semaphore.release()

    def _execute_job(self, job: ClipJob) -> None:
        job_dir = self.downloads_root / job.job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        ffmpeg_path = find_ffmpeg_executable()
        assert ffmpeg_path is not None

        def update(
            *,
            status: str | None = None,
            stage_label: str | None = None,
            percent: float | None = None,
            speed: str | None = None,
            eta: str | None = None,
        ) -> None:
            with self._lock:
                if status is not None:
                    job.status = status
                if stage_label is not None:
                    job.stage_label = stage_label
                if percent is not None:
                    job.percent = percent
                if speed is not None:
                    job.speed = speed
                if eta is not None:
                    job.eta = eta

        def progress_hook(d: dict[str, Any]) -> None:
            if job.cancel_event.is_set():
                raise ClipCancelled("Cancelled by user.")
            st = d.get("status")
            if st == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                downloaded = d.get("downloaded_bytes") or 0
                pct = (downloaded / total * 70.0) + 10.0 if total > 0 else min(75.0, job.percent + 1.5)
                speed_str = d.get("_speed_str")
                eta_str = d.get("_eta_str")
                update(
                    status="downloading",
                    stage_label="Downloading selected section...",
                    percent=pct,
                    speed=speed_str.strip() if isinstance(speed_str, str) else None,
                    eta=eta_str.strip() if isinstance(eta_str, str) else None,
                )
            elif st == "finished":
                update(
                    status="processing",
                    stage_label="Trimming & finalizing with FFmpeg...",
                    percent=82.0,
                    speed=None,
                    eta=None,
                )

        try:
            if job.cancel_event.is_set():
                raise ClipCancelled("Cancelled by user.")

            update(status="fetching", stage_label="Fetching stream info...", percent=5.0)
            info = fetch_video_info(job.url)
            duration = float(info.get("duration") or 0)
            title = info.get("title") or job.title or "youtube_clip"
            with self._lock:
                job.title = title

            if duration > 0 and job.start_seconds >= duration:
                raise ClipError(
                    f"Start time ({job.start_seconds:.1f}s) is past the end of the video ({duration:.1f}s)."
                )
            if duration > 0 and job.end_seconds > duration:
                with self._lock:
                    job.end_seconds = round(duration, 3)
                    job.clip_duration = round(job.end_seconds - job.start_seconds, 3)

            safe_title = sanitize_filename(title)
            tag = f"{format_filename_tag(job.start_seconds)}-{format_filename_tag(job.end_seconds)}"
            final_filename = f"{safe_title}_{tag}.{job.output_format}"
            final_path = job_dir / final_filename

            temp_template = str(job_dir / "raw_source.%(ext)s")
            accurate = job.cut_mode == "accurate"

            ydl_opts = _base_ydl_opts()
            ydl_opts.update(
                {
                    "format": _build_format_selector(job.output_format, job.quality),
                    "outtmpl": temp_template,
                    "download_ranges": download_range_func(None, [(job.start_seconds, job.end_seconds)]),
                    "force_keyframes_at_cuts": accurate,
                    "progress_hooks": [progress_hook],
                    "overwrites": True,
                }
            )
            if job.output_format in ("mp4", "webm"):
                ydl_opts["merge_output_format"] = job.output_format

            update(status="downloading", stage_label="Downloading selected section...", percent=12.0)

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([job.url])

            if job.cancel_event.is_set():
                raise ClipCancelled("Cancelled by user.")

            raw_file = _find_output_file(job_dir, job.output_format)
            if not raw_file:
                raise ClipError("Download completed, but no output file was produced.")

            # Ensure final container & codecs match user selection
            update(status="processing", stage_label="Encoding final clip with FFmpeg...", percent=88.0)

            needs_encode = (
                job.output_format in ("mp3", "m4a")
                or raw_file.suffix.lower() != f".{job.output_format.lower()}"
                or (accurate and job.output_format == "mp4")
            )

            if needs_encode:
                _ffmpeg_trim_and_encode(
                    ffmpeg_path=ffmpeg_path,
                    src_path=raw_file,
                    dst_path=final_path,
                    start_s=None,  # Already sliced by yt-dlp download_ranges
                    end_s=None,
                    output_format=job.output_format,
                    accurate=accurate,
                    cancel_event=job.cancel_event,
                )
                try:
                    raw_file.unlink(missing_ok=True)
                except OSError:
                    pass
            else:
                if raw_file != final_path:
                    raw_file.replace(final_path)

            if not final_path.is_file() or final_path.stat().st_size == 0:
                raise ClipError("Final clip file is empty or missing.")

            codec_warning: str | None = None
            if job.output_format == "mp4" and not accurate:
                vcodec = _probe_video_codec(ffmpeg_path, final_path)
                if vcodec and vcodec not in ("h264", "avc1"):
                    codec_warning = (
                        f"This Fast MP4 used '{vcodec}' (no H.264 stream at this quality). "
                        "If it won't play in your media player, try Accurate mode or 1080p."
                    )

            with self._lock:
                job.status = "done"
                job.stage_label = "Ready to download!"
                job.percent = 100.0
                job.filename = final_filename
                job.file_path = final_path
                job.file_size = final_path.stat().st_size
                job.codec_warning = codec_warning
                job.speed = None
                job.eta = None
                job.finished_at = time.time()

        except ClipCancelled:
            with self._lock:
                job.status = "cancelled"
                job.stage_label = "Cancelled"
                job.error = "Clip cancelled."
                job.finished_at = time.time()
            self._remove_job_dir(job.job_id)
        except ClipError as exc:
            with self._lock:
                job.status = "error"
                job.stage_label = "Failed"
                job.error = str(exc)
                job.finished_at = time.time()
            self._remove_job_dir(job.job_id)
        except DownloadError as exc:
            with self._lock:
                job.status = "error"
                job.stage_label = "Failed"
                job.error = _friendly_yt_error(exc)
                job.finished_at = time.time()
            self._remove_job_dir(job.job_id)
        except Exception as exc:
            with self._lock:
                job.status = "error"
                job.stage_label = "Failed"
                job.error = _friendly_yt_error(exc)
                job.finished_at = time.time()
            self._remove_job_dir(job.job_id)
