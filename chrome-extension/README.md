# ClipTube Chrome Extension (Manifest V3)

Clip any YouTube video straight from your browser toolbar with live timestamp capture.

## How to Install in Chrome / Edge / Brave (takes 30 seconds)

1. Open **`chrome://extensions`** (or `edge://extensions` / `brave://extensions`).
2. Turn ON **Developer mode** (top-right toggle).
3. Click **Load unpacked**.
4. Select this folder:
   ```
   C:\Users\sirig\youtube_clip\chrome-extension
   ```
5. Pin **ClipTube** to your toolbar!

## Usage

1. Make sure ClipTube is running locally (`.\start.ps1` → `http://127.0.0.1:8000`).
2. Open any YouTube video and click the **ClipTube** extension icon.
3. It automatically grabs the video URL and current playback time — adjust **Start** / **End**, pick format & quality, and click **Clip & Download**.
4. Click **Server URL** inside the popup if you want to point it at a different port or deployed URL.
