# ClipTube — YouTube Timestamp Clip Downloader

[![CI](https://github.com/darahas-122/cliptube/actions/workflows/ci.yml/badge.svg)](https://github.com/darahas-122/cliptube/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-ff4d5a.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12+-38bdf8.svg)](https://www.python.org/)
[![PWA Ready](https://img.shields.io/badge/PWA-Installable-22c55e.svg)](#install-as-an-app-pwa)

A modern, installable web app (**PWA**) that lets you paste any public YouTube link, visually select start and end timestamps, preview the clipped result right in your browser, and download it as **MP4**, **WebM**, **MP3**, or **M4A**.

---

## Features

- **Visual Timeline & Player Sync:** Dual-handle range scrubber synced with the embedded YouTube player, `-1s` / `+1s` nudge buttons, **Use player time** (`I` / `O` shortcuts), **Preview Clip**, and clickable **chapter chips**.
- **Embed Fallback & Inline Clip Player:** Automatically handles videos where YouTube disables external iframe embedding (`playable_in_embed: false`, errors `101`/`150`/`153`) and streams every finished clip inline (`/api/stream/{job_id}`) with HTML5 `<video>` / `<audio>` seeking.
- **Flexible Timestamps:** Accepts `HH:MM:SS`, `MM:SS`, decimal seconds (`1:23.5`), plain seconds (`90`), or unit format (`1m30s`). Links with `?t=` auto-fill the start time.
- **H.264/AAC Compatibility:** Both **Accurate** (frame-exact re-encode) and **Fast** (stream copy) modes prefer H.264 (`avc1`) + AAC (`mp4a`) for MP4 so clips play reliably on Windows, macOS, phones, and browsers.
- **Live Progress & Session History:** Real-time percentage, speed/ETA, cancel button, automatic browser download, and local session history with 2-hour auto-cleanup.
- **Installable App (PWA):** Includes `manifest.json`, vector & PNG icons (`192x192`, `512x512`), offline shell Service Worker (`sw.js`), and an **Install App** prompt on desktop and mobile.
- **Safe by Design:** Strict YouTube host allowlist, subprocess argument lists (no `shell=True`), sanitized filenames, path-traversal guards, and explicit handling for DRM/private/age-restricted/live videos.

---

## Tech Stack

- **Backend:** Python 3.12, FastAPI, Uvicorn, Pydantic, `yt-dlp`, FFmpeg (`imageio-ffmpeg` locally / system `ffmpeg` in Docker)
- **Frontend:** Vanilla HTML5, CSS3, ES6 JavaScript, YouTube IFrame API, Web App Manifest + Service Worker
- **Deployment:** Docker + Render Blueprint (`render.yaml`) + GitHub Actions CI

---

## Quick Start (Local Windows)

```powershell
git clone https://github.com/darahas-122/cliptube.git
cd cliptube
.\start.ps1
```

Then open **http://127.0.0.1:8000**.

### Local (macOS / Linux)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

### Run with Docker

```bash
docker build -t cliptube .
docker run -p 8000:8000 cliptube
```

---

## Deploy to the Cloud (Render)

> **Why not GitHub Pages?** GitHub Pages only serves static HTML/CSS/JS files. ClipTube needs a server runtime for **Python (`yt-dlp`) + `ffmpeg`**, so it deploys as a Docker web service.

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/darahas-122/cliptube)

1. Push this repository to GitHub (`https://github.com/darahas-122/cliptube`).
2. Click **Deploy to Render** above (or create a **Blueprint** in Render pointing to this repo).
3. Render automatically builds from [Dockerfile](Dockerfile) using [render.yaml](render.yaml) and monitors `/api/health`.

---

## Standalone Android App (APK — No Server Needed)

ClipTube also includes a **standalone native Android app** (`android/`) powered by on-device **`yt-dlp` + `FFmpeg`** (`youtubedl-android`). It runs directly on your phone's own mobile/Wi-Fi internet — **no Render, no Cloudflare, and no laptop required**.

- **Download APK (most modern phones):** [ClipTube-arm64.apk](https://github.com/darahas-122/cliptube/releases/latest/download/ClipTube-arm64.apk)
- **Older 32-bit phones:** [ClipTube-armv7.apk](https://github.com/darahas-122/cliptube/releases/latest/download/ClipTube-armv7.apk)
- **Features:** Paste one YouTube URL (or tap **Share → ClipTube** inside the YouTube app), trim with the dual-handle slider, choose **MP4 / WebM / MP3 / M4A** (`Accurate` or `Fast`), save straight to `Downloads/ClipTube/`, **Play**, **Share**, and one-tap in-app **Update** for `yt-dlp`.

---

## Install as an App (PWA)

Once deployed on HTTPS (or running on `http://127.0.0.1:8000`):
- **Chrome / Edge (Desktop):** Click **Install App** in the top bar (or the install icon in the address bar).
- **Android (Chrome):** Menu → **Install app** / **Add to Home screen**.
- **iOS (Safari):** Share → **Add to Home Screen**.

---

## Chrome Extension (Manifest V3)

ClipTube also ships a companion Chrome extension in [`chrome-extension/`](chrome-extension/) that captures live playback timestamps directly from the YouTube video you're watching.

1. Open `chrome://extensions` (or `edge://extensions` / `brave://extensions`).
2. Enable **Developer mode**.
3. Click **Load unpacked** and select `chrome-extension`.
4. Pin **ClipTube** to your toolbar and click it on any YouTube video.

---

## Running Tests

```bash
python -m unittest discover -s tests -v
```

---

## Keyboard Shortcuts

| Key | Action |
|---|---|
| `I` | Set clip **Start** to current player time |
| `O` | Set clip **End** to current player time |
| `Space` | Play / Pause embedded preview |

---

## Disclaimer

ClipTube runs with `yt-dlp` and `ffmpeg` and does not bypass DRM, paywalls, age gates, or private-video permissions. Please only download content you own or have permission to save.

## License

[MIT](LICENSE)
