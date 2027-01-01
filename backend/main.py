"""FastAPI backend for ClipTube — YouTube Timestamp Clip Downloader."""

from __future__ import annotations

import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .clipper import (
    ClipError,
    ClipJobManager,
    fetch_video_info,
    get_tool_diagnostics,
)
from .timestamps import parse_timestamp

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
DOWNLOADS_DIR = BASE_DIR / "downloads"
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

job_manager = ClipJobManager(DOWNLOADS_DIR)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    job_manager.cleanup_orphaned_dirs()
    yield


app = FastAPI(title="ClipTube — YouTube Timestamp Downloader", version="1.0.0", lifespan=lifespan)

# Allow the companion ClipTube Chrome extension and local dev origins to call the API
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^(chrome-extension://[a-p]{32}|http://(127\.0\.0\.1|localhost)(:\d+)?)$",
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Session-Id"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    return response


def _normalize_session_id(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if not _SESSION_ID_RE.fullmatch(cleaned):
        return None
    return cleaned


class InfoRequest(BaseModel):
    url: str = Field(..., min_length=5, max_length=500)


class ValidateTimestampRequest(BaseModel):
    value: str | float | int


class ClipRequest(BaseModel):
    url: str = Field(..., min_length=5, max_length=500)
    start_time: str | float | int
    end_time: str | float | int
    output_format: Literal["mp4", "webm", "mp3", "m4a"] = "mp4"
    quality: str = "best"
    cut_mode: Literal["accurate", "fast"] = "accurate"
    title: str | None = None


@app.get("/api/health")
def health_check() -> dict:
    diag = get_tool_diagnostics()
    env = (
        "cloud"
        if (os.getenv("RENDER") or os.getenv("RAILWAY_ENVIRONMENT") or os.getenv("FLY_APP_NAME"))
        else "local"
    )
    return {"status": "ok", "environment": env, **diag}


@app.post("/api/info")
def video_info(payload: InfoRequest) -> dict:
    try:
        return fetch_video_info(payload.url)
    except ClipError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/clip")
def start_clip(
    payload: ClipRequest,
    x_session_id: str | None = Header(default=None, alias="X-Session-Id"),
) -> dict:
    try:
        job = job_manager.create_job(
            raw_url=payload.url,
            start_raw=payload.start_time,
            end_raw=payload.end_time,
            output_format=payload.output_format,
            quality=payload.quality,
            cut_mode=payload.cut_mode,
            known_title=payload.title,
            session_id=_normalize_session_id(x_session_id),
        )
        return job.to_dict()
    except ClipError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/validate-timestamp")
def validate_timestamp(body: ValidateTimestampRequest) -> dict:
    try:
        secs = parse_timestamp(body.value)
        return {"valid": True, "seconds": secs}
    except ValueError as exc:
        return {"valid": False, "error": str(exc)}


@app.get("/api/jobs")
def list_jobs(
    x_session_id: str | None = Header(default=None, alias="X-Session-Id"),
) -> dict:
    return {"jobs": job_manager.list_jobs(session_id=_normalize_session_id(x_session_id))}


@app.get("/api/jobs/{job_id}")
def get_job(
    job_id: str,
    x_session_id: str | None = Header(default=None, alias="X-Session-Id"),
) -> dict:
    job = job_manager.get_job(job_id, session_id=_normalize_session_id(x_session_id))
    if not job:
        raise HTTPException(status_code=404, detail="Clip job not found or expired.")
    return job.to_dict()


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(
    job_id: str,
    x_session_id: str | None = Header(default=None, alias="X-Session-Id"),
) -> dict:
    ok = job_manager.cancel_job(job_id, session_id=_normalize_session_id(x_session_id))
    if not ok:
        raise HTTPException(status_code=400, detail="Job cannot be cancelled or was not found.")
    return {"cancelled": True, "job_id": job_id}


@app.delete("/api/jobs/{job_id}")
def delete_job(
    job_id: str,
    x_session_id: str | None = Header(default=None, alias="X-Session-Id"),
) -> dict:
    ok = job_manager.delete_job(job_id, session_id=_normalize_session_id(x_session_id))
    if not ok:
        raise HTTPException(status_code=404, detail="Job not found.")
    return {"deleted": True, "job_id": job_id}


def _resolve_job_media(job_id: str):
    job = job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Clip not found or expired.")
    if job.status != "done" or not job.file_path or not job.filename:
        raise HTTPException(status_code=409, detail="Clip is not ready yet.")

    resolved = job.file_path.resolve()
    root = DOWNLOADS_DIR.resolve()
    if root not in resolved.parents or not resolved.is_file():
        raise HTTPException(status_code=404, detail="Clip file is no longer available.")

    media_types = {
        "mp4": "video/mp4",
        "webm": "video/webm",
        "mp3": "audio/mpeg",
        "m4a": "audio/mp4",
    }
    return job, resolved, media_types.get(job.output_format, "application/octet-stream")


@app.get("/api/download/{job_id}")
def download_clip(job_id: str):
    job, resolved, media_type = _resolve_job_media(job_id)
    return FileResponse(
        path=str(resolved),
        filename=job.filename,
        media_type=media_type,
    )


@app.get("/api/stream/{job_id}")
def stream_clip(job_id: str):
    """Serve a completed clip inline for in-browser HTML5 preview with Range seeking."""
    _, resolved, media_type = _resolve_job_media(job_id)
    return FileResponse(
        path=str(resolved),
        media_type=media_type,
        headers={"Content-Disposition": "inline"},
    )


if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/manifest.json")
def serve_manifest():
    manifest_file = STATIC_DIR / "manifest.json"
    if not manifest_file.is_file():
        raise HTTPException(status_code=404, detail="Manifest not found.")
    return FileResponse(str(manifest_file), media_type="application/manifest+json")


@app.get("/sw.js")
def serve_sw():
    sw_file = STATIC_DIR / "sw.js"
    if not sw_file.is_file():
        raise HTTPException(status_code=404, detail="Service worker not found.")
    return FileResponse(
        str(sw_file),
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )


@app.get("/")
def serve_index():
    index_file = STATIC_DIR / "index.html"
    if not index_file.is_file():
        raise HTTPException(status_code=404, detail="Frontend not found.")
    return FileResponse(str(index_file), media_type="text/html")
