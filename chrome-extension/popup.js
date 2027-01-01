/* ClipTube Chrome Extension (Manifest V3) */

const DEFAULT_SERVER = "http://127.0.0.1:8000";

const el = {
  serverStatus: document.getElementById("serverStatus"),
  videoTitle: document.getElementById("videoTitle"),
  videoSub: document.getElementById("videoSub"),
  urlInput: document.getElementById("urlInput"),
  startInput: document.getElementById("startInput"),
  endInput: document.getElementById("endInput"),
  captureStartBtn: document.getElementById("captureStartBtn"),
  captureEndBtn: document.getElementById("captureEndBtn"),
  formatSelect: document.getElementById("formatSelect"),
  qualitySelect: document.getElementById("qualitySelect"),
  modeSelect: document.getElementById("modeSelect"),
  clipBtn: document.getElementById("clipBtn"),
  progressWrap: document.getElementById("progressWrap"),
  progressLabel: document.getElementById("progressLabel"),
  progressPct: document.getElementById("progressPct"),
  progressFill: document.getElementById("progressFill"),
  downloadLink: document.getElementById("downloadLink"),
  errorBox: document.getElementById("errorBox"),
  serverInput: document.getElementById("serverInput"),
  saveServerBtn: document.getElementById("saveServerBtn"),
  openStudioBtn: document.getElementById("openStudioBtn"),
};

let serverBase = DEFAULT_SERVER;
let activeTabId = null;
let pollTimer = null;

function formatTime(sec) {
  const s = Math.max(0, Math.floor(Number.isFinite(sec) ? sec : 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return h > 0 ? `${pad(h)}:${pad(m)}:${pad(rem)}` : `${pad(m)}:${pad(rem)}`;
}

function showError(msg) {
  if (!msg) {
    el.errorBox.hidden = true;
    el.errorBox.textContent = "";
    return;
  }
  el.errorBox.textContent = msg;
  el.errorBox.hidden = false;
}

function isYouTubeUrl(url) {
  try {
    const parsed = new URL(url);
    return /(^|\.)(youtube\.com|youtu\.be|youtube-nocookie\.com)$/i.test(parsed.hostname);
  } catch {
    return false;
  }
}

async function getServerBase() {
  const saved = await chrome.storage.local.get(["cliptubeServer"]);
  return (saved.cliptubeServer || DEFAULT_SERVER).replace(/\/+$/, "");
}

async function checkServer() {
  el.serverStatus.className = "status";
  el.serverStatus.textContent = "Checking…";
  try {
    const res = await fetch(`${serverBase}/api/health`);
    const data = await res.json();
    if (res.ok && data.yt_dlp_ready && data.ffmpeg_ready) {
      el.serverStatus.className = "status ok";
      el.serverStatus.textContent = "Connected";
    } else {
      el.serverStatus.className = "status err";
      el.serverStatus.textContent = "Engine error";
    }
  } catch {
    el.serverStatus.className = "status err";
    el.serverStatus.textContent = "Offline";
  }
}

async function readActiveVideoTime() {
  if (!activeTabId) return null;
  try {
    const [result] = await chrome.scripting.executeScript({
      target: { tabId: activeTabId },
      func: () => {
        const video = document.querySelector("video");
        return video ? { currentTime: video.currentTime || 0, duration: video.duration || 0 } : null;
      },
    });
    return result?.result || null;
  } catch {
    return null;
  }
}

async function detectActiveTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab || !tab.url) return;
  activeTabId = tab.id;

  if (!isYouTubeUrl(tab.url)) {
    el.videoTitle.textContent = "Not a YouTube tab";
    el.videoSub.textContent = "Paste any YouTube URL below or open a YouTube video.";
    return;
  }

  el.urlInput.value = tab.url;
  el.videoTitle.textContent = (tab.title || "YouTube video").replace(/\s*-\s*YouTube$/i, "");

  const timing = await readActiveVideoTime();
  if (timing && Number.isFinite(timing.currentTime)) {
    const cur = Math.floor(timing.currentTime);
    const dur = Number.isFinite(timing.duration) && timing.duration > 0 ? Math.floor(timing.duration) : cur + 30;
    const end = Math.min(dur, cur + 30);
    el.startInput.value = formatTime(cur);
    el.endInput.value = formatTime(end > cur ? end : cur + 10);
    el.videoSub.textContent = `Video detected · Current: ${formatTime(cur)}${timing.duration ? ` / ${formatTime(dur)}` : ""}`;
  } else {
    el.videoSub.textContent = "YouTube link detected — set your start & end timestamps.";
  }
}

async function startClip() {
  const url = el.urlInput.value.trim();
  if (!url) {
    showError("Paste a YouTube URL first.");
    return;
  }

  showError("");
  el.clipBtn.disabled = true;
  el.downloadLink.hidden = true;
  el.progressWrap.hidden = false;
  el.progressLabel.textContent = "Starting…";
  el.progressPct.textContent = "0%";
  el.progressFill.style.width = "0%";

  try {
    const res = await fetch(`${serverBase}/api/clip`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url,
        start_time: el.startInput.value.trim(),
        end_time: el.endInput.value.trim(),
        output_format: el.formatSelect.value,
        quality: el.qualitySelect.value,
        cut_mode: el.modeSelect.value,
        title: el.videoTitle.textContent || null,
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Could not start clip job.");
    }
    pollJob(data.job_id);
  } catch (err) {
    showError(err.message || "Could not reach ClipTube server. Start .\\start.ps1 first.");
    el.progressWrap.hidden = true;
    el.clipBtn.disabled = false;
  }
}

function pollJob(jobId) {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    try {
      const res = await fetch(`${serverBase}/api/jobs/${jobId}`);
      if (!res.ok) throw new Error("Job lookup failed");
      const job = await res.json();
      const pct = Math.round(job.percent || 0);
      el.progressLabel.textContent = job.stage_label || job.status;
      el.progressPct.textContent = `${pct}%`;
      el.progressFill.style.width = `${pct}%`;

      if (job.status === "done") {
        clearInterval(pollTimer);
        el.clipBtn.disabled = false;
        const dlUrl = `${serverBase}${job.download_url}`;
        el.downloadLink.href = dlUrl;
        el.downloadLink.setAttribute("download", job.filename || "clip.mp4");
        el.downloadLink.hidden = false;
        if (job.codec_warning) showError(job.codec_warning);
      } else if (job.status === "error" || job.status === "cancelled") {
        clearInterval(pollTimer);
        el.clipBtn.disabled = false;
        showError(job.error || "Clip failed.");
      }
    } catch {
      // keep polling briefly on transient errors
    }
  }, 700);
}

el.captureStartBtn.addEventListener("click", async () => {
  const timing = await readActiveVideoTime();
  if (timing) el.startInput.value = formatTime(timing.currentTime);
});

el.captureEndBtn.addEventListener("click", async () => {
  const timing = await readActiveVideoTime();
  if (timing) el.endInput.value = formatTime(timing.currentTime);
});

el.formatSelect.addEventListener("change", () => {
  const isAudio = ["mp3", "m4a"].includes(el.formatSelect.value);
  el.qualitySelect.disabled = isAudio;
});

el.clipBtn.addEventListener("click", startClip);

el.saveServerBtn.addEventListener("click", async () => {
  const next = el.serverInput.value.trim().replace(/\/+$/, "") || DEFAULT_SERVER;
  serverBase = next;
  await chrome.storage.local.set({ cliptubeServer: next });
  checkServer();
});

el.openStudioBtn.addEventListener("click", () => {
  chrome.tabs.create({ url: serverBase });
});

(async () => {
  serverBase = await getServerBase();
  el.serverInput.value = serverBase;
  await Promise.all([checkServer(), detectActiveTab()]);
})();
