/* ClipTube frontend — interactive player sync, timeline slider, API polling */

(() => {
  // Per-browser session ID for isolating Session Clips on shared/cloud deployments
  function getSessionId() {
    const key = "cliptube_session_id";
    try {
      let existing = localStorage.getItem(key);
      if (existing && /^[A-Za-z0-9_-]{8,64}$/.test(existing)) return existing;
      const bytes = new Uint8Array(12);
      if (window.crypto?.getRandomValues) {
        window.crypto.getRandomValues(bytes);
      } else {
        for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
      }
      existing = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
      localStorage.setItem(key, existing);
      return existing;
    } catch {
      return "";
    }
  }

  function apiFetch(url, options = {}) {
    const headers = new Headers(options.headers || {});
    if (state.sessionId) {
      headers.set("X-Session-Id", state.sessionId);
    }
    return fetch(url, { ...options, headers });
  }

  const state = {
    video: null, // metadata from /api/info
    startSec: 0,
    endSec: 30,
    cutMode: "accurate",
    player: null,
    playerReady: false,
    playerCreating: false,
    pendingVideoId: null,
    ytApiReady: false,
    previewActive: false,
    activeJobId: null,
    pollTimer: null,
    playheadTimer: null,
    autoDownloadedJobs: new Set(),
    engineReady: false,
    sessionId: "",
  };
  state.sessionId = getSessionId();

  // DOM refs
  const el = {
    brandTag: document.getElementById("brandTag"),
    engineDot: document.getElementById("engineDot"),
    engineText: document.getElementById("engineText"),
    engineTextShort: document.getElementById("engineTextShort"),
    urlForm: document.getElementById("urlForm"),
    urlInput: document.getElementById("urlInput"),
    clearUrlBtn: document.getElementById("clearUrlBtn"),
    pasteUrlBtn: document.getElementById("pasteUrlBtn"),
    loadVideoBtn: document.getElementById("loadVideoBtn"),
    globalError: document.getElementById("globalError"),
    globalErrorText: document.getElementById("globalErrorText"),
    emptyHints: document.getElementById("emptyHints"),
    studioSection: document.getElementById("studioSection"),
    thumbnailFallback: document.getElementById("thumbnailFallback"),
    embedBlockedOverlay: document.getElementById("embedBlockedOverlay"),
    embedNoticeSub: document.getElementById("embedNoticeSub"),
    watchOnYouTubeLink: document.getElementById("watchOnYouTubeLink"),
    clipPreviewWrap: document.getElementById("clipPreviewWrap"),
    videoTitle: document.getElementById("videoTitle"),
    videoChannel: document.getElementById("videoChannel"),
    videoDurationMeta: document.getElementById("videoDurationMeta"),
    videoViewsMeta: document.getElementById("videoViewsMeta"),
    rangeStartBadge: document.getElementById("rangeStartBadge"),
    rangeEndBadge: document.getElementById("rangeEndBadge"),
    timelineTrack: document.getElementById("timelineTrack"),
    timelineSelection: document.getElementById("timelineSelection"),
    timelinePlayhead: document.getElementById("timelinePlayhead"),
    handleStart: document.getElementById("handleStart"),
    handleEnd: document.getElementById("handleEnd"),
    playerCurrentTimeLabel: document.getElementById("playerCurrentTimeLabel"),
    timelineMaxLabel: document.getElementById("timelineMaxLabel"),
    previewClipBtn: document.getElementById("previewClipBtn"),
    previewBtnLabel: document.getElementById("previewBtnLabel"),
    resetRangeBtn: document.getElementById("resetRangeBtn"),
    chaptersBox: document.getElementById("chaptersBox"),
    chaptersList: document.getElementById("chaptersList"),
    clipDurationPill: document.getElementById("clipDurationPill"),
    startInput: document.getElementById("startInput"),
    endInput: document.getElementById("endInput"),
    setStartFromPlayerBtn: document.getElementById("setStartFromPlayerBtn"),
    setEndFromPlayerBtn: document.getElementById("setEndFromPlayerBtn"),
    timestampError: document.getElementById("timestampError"),
    formatSelect: document.getElementById("formatSelect"),
    qualityGroup: document.getElementById("qualityGroup"),
    qualitySelect: document.getElementById("qualitySelect"),
    downloadClipBtn: document.getElementById("downloadClipBtn"),
    downloadBtnLabel: document.getElementById("downloadBtnLabel"),
    activeJobCard: document.getElementById("activeJobCard"),
    activeJobBadge: document.getElementById("activeJobBadge"),
    activeJobTitle: document.getElementById("activeJobTitle"),
    activeJobStage: document.getElementById("activeJobStage"),
    activeJobPct: document.getElementById("activeJobPct"),
    cancelJobBtn: document.getElementById("cancelJobBtn"),
    activeDownloadLink: document.getElementById("activeDownloadLink"),
    activeProgressBar: document.getElementById("activeProgressBar"),
    activeProgressFill: document.getElementById("activeProgressFill"),
    activeJobMeta: document.getElementById("activeJobMeta"),
    activeJobError: document.getElementById("activeJobError"),
    activeCodecWarning: document.getElementById("activeCodecWarning"),
    historySection: document.getElementById("historySection"),
    historyList: document.getElementById("historyList"),
  };

  // --- Timestamp helpers ---
  function formatTime(sec, showFraction = false) {
    const safe = Math.max(0, Number.isFinite(sec) ? sec : 0);
    const totalMs = Math.round(safe * 1000);
    const ms = totalMs % 1000;
    const totalS = Math.floor(totalMs / 1000);
    const h = Math.floor(totalS / 3600);
    const m = Math.floor((totalS % 3600) / 60);
    const s = totalS % 60;
    const pad = (n) => String(n).padStart(2, "0");
    let out = h > 0 ? `${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
    if (showFraction && ms >= 100) {
      out += `.${Math.floor(ms / 100)}`;
    }
    return out;
  }

  function parseTime(raw) {
    if (typeof raw !== "string") return null;
    const trimmed = raw.trim();
    if (!trimmed) return null;

    if (/^\d+(\.\d+)?$/.test(trimmed)) {
      const val = parseFloat(trimmed);
      return Number.isFinite(val) && val >= 0 ? val : null;
    }

    if (trimmed.includes(":")) {
      const parts = trimmed.split(":");
      if (parts.length !== 2 && parts.length !== 3) return null;
      const nums = parts.map((p) => Number(p));
      if (nums.some((n) => !Number.isFinite(n) || n < 0)) return null;
      if (parts.length === 2) {
        if (nums[1] >= 60) return null;
        return Math.round((nums[0] * 60 + nums[1]) * 1000) / 1000;
      }
      if (nums[1] >= 60 || nums[2] >= 60) return null;
      return Math.round((nums[0] * 3600 + nums[1] * 60 + nums[2]) * 1000) / 1000;
    }

    const match = /^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+(?:\.\d+)?)s?)?$/i.exec(trimmed);
    if (match && (match[1] || match[2] || match[3])) {
      const h = parseInt(match[1] || "0", 10);
      const m = parseInt(match[2] || "0", 10);
      const s = parseFloat(match[3] || "0");
      return Math.round((h * 3600 + m * 60 + s) * 1000) / 1000;
    }
    return null;
  }

  function formatBytes(bytes) {
    if (!bytes || bytes <= 0) return "";
    const units = ["B", "KB", "MB", "GB"];
    let idx = 0;
    let val = bytes;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx++;
    }
    return `${val.toFixed(val >= 100 || idx === 0 ? 0 : 1)} ${units[idx]}`;
  }

  function formatViews(n) {
    if (!n || n <= 0) return "";
    if (n >= 1e9) return `${(n / 1e9).toFixed(1)}B views`;
    if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M views`;
    if (n >= 1e3) return `${(n / 1e3).toFixed(1)}K views`;
    return `${n} views`;
  }

  function showGlobalError(msg) {
    if (!msg) {
      el.globalError.hidden = true;
      el.globalErrorText.textContent = "";
      return;
    }
    el.globalErrorText.textContent = msg;
    el.globalError.hidden = false;
  }

  function showTimestampError(msg) {
    if (!msg) {
      el.timestampError.hidden = true;
      el.timestampError.textContent = "";
      return;
    }
    el.timestampError.textContent = msg;
    el.timestampError.hidden = false;
  }

  function setLoadingInfo(loading) {
    el.loadVideoBtn.disabled = loading;
    el.loadVideoBtn.querySelector(".btn-label").textContent = loading ? "Loading…" : "Load Video";
    el.loadVideoBtn.querySelector(".spinner").hidden = !loading;
  }

  // --- Engine health (with cold-start retry for sleeping cloud containers) ---
  async function checkHealth(attempt = 1) {
    try {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 8000);
      const res = await fetch("/api/health", { signal: controller.signal });
      clearTimeout(timeout);
      if (!res.ok) throw new Error("Health not ok");
      const data = await res.json();
      if (data.yt_dlp_ready && data.ffmpeg_ready) {
        state.engineReady = true;
        el.engineDot.className = "status-dot ready";
        el.engineText.textContent = `Ready · yt-dlp ${data.yt_dlp_version}`;
        if (el.engineTextShort) el.engineTextShort.textContent = "Ready";
      } else {
        state.engineReady = false;
        el.engineDot.className = "status-dot error";
        const msg = data.ffmpeg_ready ? "yt-dlp missing" : "FFmpeg missing";
        el.engineText.textContent = msg;
        if (el.engineTextShort) el.engineTextShort.textContent = msg;
      }
      if (el.brandTag && data.environment) {
        el.brandTag.textContent = data.environment === "cloud" ? "Web" : "Local";
      }
    } catch {
      state.engineReady = false;
      if (attempt < 6) {
        el.engineDot.className = "status-dot";
        el.engineText.textContent = "Waking server…";
        if (el.engineTextShort) el.engineTextShort.textContent = "Waking…";
        setTimeout(() => checkHealth(attempt + 1), 3500);
      } else {
        el.engineDot.className = "status-dot error";
        el.engineText.textContent = "Backend unreachable";
        if (el.engineTextShort) el.engineTextShort.textContent = "Offline";
      }
    }
  }

  // --- YouTube IFrame API ---
  window.onYouTubeIframeAPIReady = () => {
    state.ytApiReady = true;
    if (state.video) {
      mountYouTubePlayer(state.video.video_id);
    }
  };
  // Handle race where the IFrame API finished loading before app.js ran
  if (window.YT && window.YT.Player) {
    state.ytApiReady = true;
  }

  function applyIframeAttributes() {
    const iframe = state.player?.getIframe?.();
    if (!iframe) return;
    iframe.setAttribute("referrerpolicy", "strict-origin-when-cross-origin");
    iframe.setAttribute(
      "allow",
      "accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
    );
    iframe.setAttribute("allowfullscreen", "true");
  }

  function showEmbedBlocked(message) {
    if (!state.video) return;
    if (state.player && typeof state.player.stopVideo === "function") {
      try {
        state.player.stopVideo();
      } catch {
        // ignore if player wasn't ready
      }
    }
    const t = Math.floor(state.startSec || 0);
    el.watchOnYouTubeLink.href = `${state.video.url}${t > 0 ? `&t=${t}s` : ""}`;
    if (message) el.embedNoticeSub.textContent = message;
    el.thumbnailFallback.hidden = false;
    el.embedBlockedOverlay.hidden = false;
  }

  function hideEmbedBlocked() {
    el.embedBlockedOverlay.hidden = true;
  }

  function mountYouTubePlayer(videoId) {
    if (!state.ytApiReady && window.YT && window.YT.Player) {
      state.ytApiReady = true;
    }
    if (!state.ytApiReady || !window.YT || !window.YT.Player) return;

    if (state.video && state.video.playable_in_embed === false) {
      showEmbedBlocked(
        "The video owner disabled embedded playback on other sites. It still plays on YouTube, and you can type timestamps below to clip & download it — then play the clip right here."
      );
      return;
    }

    hideEmbedBlocked();

    if (state.player && state.playerReady && typeof state.player.cueVideoById === "function") {
      applyIframeAttributes();
      el.thumbnailFallback.hidden = true;
      state.player.cueVideoById({ videoId, startSeconds: Math.floor(state.startSec) });
      return;
    }

    // Avoid calling new YT.Player() again while the first player is still initializing
    if (state.playerCreating) {
      state.pendingVideoId = videoId;
      return;
    }

    state.playerReady = false;
    state.playerCreating = true;
    state.pendingVideoId = null;
    const container = document.getElementById("ytPlayerContainer");
    if (!container) {
      state.playerCreating = false;
      return;
    }

    state.player = new window.YT.Player("ytPlayerContainer", {
      videoId,
      playerVars: {
        rel: 0,
        modestbranding: 1,
        playsinline: 1,
        enablejsapi: 1,
        origin: window.location.origin,
      },
      events: {
        onReady: () => {
          state.playerReady = true;
          state.playerCreating = false;
          applyIframeAttributes();
          el.thumbnailFallback.hidden = true;
          hideEmbedBlocked();
          startPlayheadSync();
          if (state.pendingVideoId) {
            const nextId = state.pendingVideoId;
            state.pendingVideoId = null;
            if (state.video && state.video.playable_in_embed === false) {
              showEmbedBlocked(
                "The video owner disabled embedded playback on other sites. It still plays on YouTube, and you can type timestamps below to clip & download it — then play the clip right here."
              );
            } else {
              state.player.cueVideoById?.({ videoId: nextId, startSeconds: Math.floor(state.startSec) });
            }
          }
        },
        onStateChange: (event) => {
          if (event.data === window.YT.PlayerState.PAUSED || event.data === window.YT.PlayerState.ENDED) {
            if (state.previewActive && event.data === window.YT.PlayerState.ENDED) {
              stopPreview();
            }
          }
        },
        onError: (event) => {
          const code = event?.data;
          if (code === 101 || code === 150) {
            showEmbedBlocked(
              "The video owner disabled embedded playback on external sites (YouTube error " + code + "). Clipping & downloading still work normally — you can play the clipped file right here when ready."
            );
          } else if (code === 153) {
            showEmbedBlocked(
              "YouTube rejected the embedded player referrer (error 153). Try hard-refreshing (Ctrl+F5) — or clip directly using timestamps below."
            );
          } else {
            showEmbedBlocked(
              "YouTube couldn't play this video in the embedded preview (error " + code + "). You can still watch it on YouTube and clip & download it below."
            );
          }
        },
      },
    });
    applyIframeAttributes();
  }

  function startPlayheadSync() {
    if (state.playheadTimer) clearInterval(state.playheadTimer);
    state.playheadTimer = setInterval(() => {
      if (!state.playerReady || !state.player || !state.video) return;
      const cur = Number(state.player.getCurrentTime?.() || 0);
      const dur = state.video.duration || 1;
      const pct = Math.min(100, Math.max(0, (cur / dur) * 100));
      el.timelinePlayhead.style.left = `${pct}%`;
      el.playerCurrentTimeLabel.textContent = `Playhead: ${formatTime(cur)}`;

      if (state.previewActive && cur >= state.endSec - 0.1) {
        state.player.pauseVideo?.();
        stopPreview();
      }
    }, 150);
  }

  function stopPreview() {
    state.previewActive = false;
    el.previewBtnLabel.textContent = "Preview Clip";
    el.previewClipBtn.setAttribute("aria-pressed", "false");
  }

  function clearClipPreviewMedia() {
    const media = el.clipPreviewWrap.querySelector("video, audio");
    if (media) {
      try {
        media.pause();
        media.removeAttribute("src");
        media.load();
      } catch {
        // ignore cleanup errors
      }
    }
    el.clipPreviewWrap.innerHTML = "";
    el.clipPreviewWrap.dataset.jobId = "";
    el.clipPreviewWrap.hidden = true;
  }

  // --- Timeline & Range sync ---
  function updateRangeUI({ skipInputs = false } = {}) {
    const dur = state.video?.duration || 0;
    const s = state.startSec;
    const e = state.endSec;

    if (!skipInputs) {
      el.startInput.value = formatTime(s, s % 1 !== 0);
      el.endInput.value = formatTime(e, e % 1 !== 0);
    }

    el.rangeStartBadge.textContent = formatTime(s, s % 1 !== 0);
    el.rangeEndBadge.textContent = formatTime(e, e % 1 !== 0);

    const clipDur = Math.max(0, e - s);
    el.clipDurationPill.textContent = formatTime(clipDur, clipDur % 1 !== 0);

    if (dur > 0) {
      const startPct = Math.min(100, Math.max(0, (s / dur) * 100));
      const endPct = Math.min(100, Math.max(0, (e / dur) * 100));
      el.timelineSelection.style.left = `${startPct}%`;
      el.timelineSelection.style.width = `${Math.max(0, endPct - startPct)}%`;
      el.handleStart.style.left = `${startPct}%`;
      el.handleEnd.style.left = `${endPct}%`;
      el.handleStart.setAttribute("aria-valuenow", String(Math.round(s)));
      el.handleStart.setAttribute("aria-valuemax", String(Math.round(dur)));
      el.handleEnd.setAttribute("aria-valuenow", String(Math.round(e)));
      el.handleEnd.setAttribute("aria-valuemax", String(Math.round(dur)));
    }

    const valid = validateCurrentRange();
    el.downloadClipBtn.disabled = !valid || !state.video;
  }

  function validateCurrentRange() {
    const dur = state.video?.duration || 0;
    if (state.startSec < 0 || state.endSec < 0) {
      showTimestampError("Timestamps cannot be negative.");
      return false;
    }
    if (state.endSec <= state.startSec) {
      showTimestampError("End time must be after start time.");
      return false;
    }
    if (state.endSec - state.startSec < 0.5) {
      showTimestampError("Clip must be at least 0.5 seconds long.");
      return false;
    }
    if (dur > 0 && state.startSec >= dur) {
      showTimestampError(`Start time must be before video end (${formatTime(dur)}).`);
      return false;
    }
    if (dur > 0 && state.endSec > dur + 0.5) {
      showTimestampError(`End time (${formatTime(state.endSec)}) exceeds video length (${formatTime(dur)}).`);
      return false;
    }
    if (state.endSec - state.startSec > 3600) {
      showTimestampError("Maximum single clip length is 60 minutes.");
      return false;
    }
    showTimestampError("");
    return true;
  }

  function setStart(sec, seekPlayer = false) {
    const dur = state.video?.duration || 0;
    let next = Math.max(0, sec);
    if (dur > 0) next = Math.min(next, Math.max(0, dur - 0.5));
    state.startSec = Math.round(next * 10) / 10;
    if (state.endSec <= state.startSec + 0.5 && dur > 0) {
      state.endSec = Math.min(dur, state.startSec + 10);
    }
    updateRangeUI();
    if (seekPlayer && state.playerReady) {
      state.player.seekTo?.(state.startSec, true);
    }
  }

  function setEnd(sec, seekPlayer = false) {
    const dur = state.video?.duration || 0;
    let next = Math.max(0.5, sec);
    if (dur > 0) next = Math.min(next, dur);
    state.endSec = Math.round(next * 10) / 10;
    if (state.startSec >= state.endSec - 0.5) {
      state.startSec = Math.max(0, state.endSec - 10);
    }
    updateRangeUI();
    if (seekPlayer && state.playerReady) {
      state.player.seekTo?.(state.endSec, true);
    }
  }

  // Timeline drag logic
  function bindTimelineDrag() {
    let dragging = null; // "start" | "end" | null

    const secFromClientX = (clientX) => {
      const rect = el.timelineTrack.getBoundingClientRect();
      const ratio = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width));
      return ratio * (state.video?.duration || 0);
    };

    const onMove = (e) => {
      if (!dragging || !state.video?.duration) return;
      const sec = secFromClientX(e.clientX);
      if (dragging === "start") {
        state.startSec = Math.round(Math.min(sec, state.endSec - 1) * 10) / 10;
        state.startSec = Math.max(0, state.startSec);
      } else {
        state.endSec = Math.round(Math.max(sec, state.startSec + 1) * 10) / 10;
        state.endSec = Math.min(state.video.duration, state.endSec);
      }
      updateRangeUI();
    };

    const onUp = () => {
      if (!dragging) return;
      const target = dragging === "start" ? state.startSec : state.endSec;
      dragging = null;
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      if (state.playerReady) {
        state.player.seekTo?.(target, true);
      }
    };

    el.handleStart.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      e.stopPropagation();
      dragging = "start";
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    });

    el.handleEnd.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      e.stopPropagation();
      dragging = "end";
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    });

    // Keyboard accessibility for range slider handles
    const bindHandleKeys = (handle, kind) => {
      handle.addEventListener("keydown", (e) => {
        if (!state.video?.duration) return;
        const step = e.shiftKey ? 10 : 1;
        if (e.key === "ArrowLeft" || e.key === "ArrowDown") {
          e.preventDefault();
          if (kind === "start") setStart(state.startSec - step, true);
          else setEnd(state.endSec - step, false);
        } else if (e.key === "ArrowRight" || e.key === "ArrowUp") {
          e.preventDefault();
          if (kind === "start") setStart(state.startSec + step, true);
          else setEnd(state.endSec + step, false);
        }
      });
    };
    bindHandleKeys(el.handleStart, "start");
    bindHandleKeys(el.handleEnd, "end");

    // Clicking the track seeks the player
    el.timelineTrack.addEventListener("click", (e) => {
      if (e.target === el.handleStart || e.target === el.handleEnd) return;
      if (!state.video?.duration || !state.playerReady) return;
      const sec = secFromClientX(e.clientX);
      state.player.seekTo?.(sec, true);
    });
  }

  // --- Video Info Lookup ---
  async function loadVideo(url) {
    const trimmed = (url || "").trim();
    if (!trimmed) {
      showGlobalError("Please paste a YouTube URL.");
      return;
    }

    showGlobalError("");
    stopPreview();
    setLoadingInfo(true);

    try {
      const res = await fetch("/api/info", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: trimmed }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || "Could not load video info.");
      }

      state.video = data;
      el.emptyHints.hidden = true;
      el.studioSection.hidden = false;

      el.thumbnailFallback.src = data.thumbnail;
      el.thumbnailFallback.hidden = false;
      hideEmbedBlocked();
      el.videoTitle.textContent = data.title;
      el.videoChannel.textContent = data.channel;
      el.videoDurationMeta.textContent = formatTime(data.duration);
      el.timelineMaxLabel.textContent = formatTime(data.duration);

      const viewsLabel = formatViews(data.view_count);
      el.videoViewsMeta.textContent = viewsLabel;
      el.videoViewsMeta.hidden = !viewsLabel;

      // Populate quality options
      el.qualitySelect.innerHTML = `<option value="best">Best available</option>`;
      (data.available_qualities || []).forEach((h) => {
        const opt = document.createElement("option");
        opt.value = `${h}p`;
        opt.textContent = `${h}p${h >= 2160 ? " (4K)" : h >= 1080 ? " (HD)" : ""}`;
        el.qualitySelect.appendChild(opt);
      });
      if ((data.available_qualities || []).includes(1080)) {
        el.qualitySelect.value = "1080p";
      }

      // Default start/end range (use ?t= if present in URL)
      const dur = data.duration || 0;
      const startInit = data.initial_start != null ? Math.min(data.initial_start, Math.max(0, dur - 1)) : 0;
      const endInit = dur > 0 ? Math.min(dur, startInit + 30) : startInit + 30;
      state.startSec = Math.round(startInit * 10) / 10;
      state.endSec = Math.round(Math.max(state.startSec + 1, endInit) * 10) / 10;

      // Render chapters
      renderChapters(data.chapters || []);

      updateRangeUI();
      mountYouTubePlayer(data.video_id);
      el.studioSection.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (err) {
      showGlobalError(err.message || "Failed to load video.");
    } finally {
      setLoadingInfo(false);
    }
  }

  function renderChapters(chapters) {
    el.chaptersList.innerHTML = "";
    if (!chapters.length) {
      el.chaptersBox.hidden = true;
      return;
    }
    el.chaptersBox.hidden = false;
    chapters.forEach((ch) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chapter-chip";
      const timeSpan = document.createElement("span");
      timeSpan.className = "mono";
      timeSpan.textContent = formatTime(ch.start);
      const titleSpan = document.createElement("span");
      titleSpan.textContent = ch.title;
      btn.appendChild(timeSpan);
      btn.appendChild(titleSpan);
      btn.addEventListener("click", () => {
        state.startSec = Math.max(0, ch.start);
        state.endSec = Math.min(state.video?.duration || ch.end, Math.max(ch.start + 1, ch.end));
        updateRangeUI();
        if (state.playerReady) {
          state.player.seekTo?.(state.startSec, true);
        }
      });
      el.chaptersList.appendChild(btn);
    });
  }

  // --- Clip Job Creation & Polling ---
  async function startClipJob() {
    if (!state.video) return;

    const parsedStart = parseTime(el.startInput.value);
    const parsedEnd = parseTime(el.endInput.value);
    if (parsedStart === null || parsedEnd === null) {
      showTimestampError("Enter valid timestamps like MM:SS, HH:MM:SS, or seconds.");
      return;
    }
    state.startSec = parsedStart;
    state.endSec = parsedEnd;
    if (!validateCurrentRange()) return;

    showGlobalError("");
    el.downloadClipBtn.disabled = true;
    el.downloadBtnLabel.textContent = "Starting…";

    try {
      const res = await apiFetch("/api/clip", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: state.video.url,
          start_time: state.startSec,
          end_time: state.endSec,
          output_format: el.formatSelect.value,
          quality: el.qualitySelect.value,
          cut_mode: state.cutMode,
          title: state.video.title,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || "Could not start clip job.");
      }

      state.activeJobId = data.job_id;
      renderActiveJob(data);
      startPollingJob(data.job_id);
      refreshHistory();
    } catch (err) {
      showGlobalError(err.message || "Failed to start clipping.");
    } finally {
      el.downloadClipBtn.disabled = false;
      el.downloadBtnLabel.textContent = "Clip & Download";
    }
  }

  function startPollingJob(jobId) {
    if (state.pollTimer) clearInterval(state.pollTimer);
    state.pollTimer = setInterval(async () => {
      try {
        const res = await apiFetch(`/api/jobs/${jobId}`);
        if (!res.ok) {
          clearInterval(state.pollTimer);
          state.pollTimer = null;
          return;
        }
        const job = await res.json();
        renderActiveJob(job);
        if (["done", "error", "cancelled"].includes(job.status)) {
          clearInterval(state.pollTimer);
          state.pollTimer = null;
          refreshHistory();
          if (job.status === "done" && job.download_url && !state.autoDownloadedJobs.has(job.job_id)) {
            state.autoDownloadedJobs.add(job.job_id);
            triggerBrowserDownload(job.download_url, job.filename);
          }
        }
      } catch {
        // transient network hiccup; keep polling
      }
    }, 600);
  }

  function triggerBrowserDownload(url, filename) {
    const a = document.createElement("a");
    a.href = url;
    if (filename) a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  function renderActiveJob(job) {
    el.activeJobCard.hidden = false;
    el.activeJobTitle.textContent = job.title || "YouTube Clip";
    el.activeJobStage.textContent = job.stage_label || "";
    const pct = Math.round(job.percent || 0);
    el.activeJobPct.textContent = `${pct}%`;
    el.activeProgressFill.style.width = `${pct}%`;
    el.activeProgressBar.setAttribute("aria-valuenow", String(pct));

    el.activeJobBadge.className = "job-badge";
    el.activeProgressFill.className = "progress-fill";
    el.activeJobError.hidden = true;
    el.activeCodecWarning.hidden = true;
    el.activeCodecWarning.textContent = "";
    el.activeDownloadLink.hidden = true;

    if (job.status === "done") {
      el.activeJobBadge.textContent = "Ready";
      el.activeJobBadge.classList.add("done");
      el.activeProgressFill.classList.add("done");
      el.cancelJobBtn.hidden = true;
      el.activeDownloadLink.hidden = false;
      el.activeDownloadLink.href = job.download_url;
      el.activeDownloadLink.setAttribute("download", job.filename || "");
      el.activeJobMeta.textContent = `${job.filename} · ${formatBytes(job.file_size)}`;
      if (job.codec_warning) {
        el.activeCodecWarning.textContent = job.codec_warning;
        el.activeCodecWarning.hidden = false;
      }
      if (job.stream_url) {
        const isAudio = ["mp3", "m4a"].includes((job.output_format || "").toLowerCase());
        const currentSrc = el.clipPreviewWrap.dataset.jobId;
        if (currentSrc !== job.job_id) {
          clearClipPreviewMedia();
          el.clipPreviewWrap.dataset.jobId = job.job_id;
          const media = document.createElement(isAudio ? "audio" : "video");
          media.controls = true;
          if (!isAudio) media.playsInline = true;
          media.preload = "metadata";
          media.src = job.stream_url;
          el.clipPreviewWrap.appendChild(media);
        }
        el.clipPreviewWrap.hidden = false;
      }
    } else if (job.status === "error" || job.status === "cancelled") {
      clearClipPreviewMedia();
      el.activeJobBadge.textContent = job.status === "cancelled" ? "Cancelled" : "Failed";
      el.activeJobBadge.classList.add(job.status);
      el.activeProgressFill.classList.add("error");
      el.cancelJobBtn.hidden = true;
      el.activeJobError.textContent = job.error || "Job did not complete.";
      el.activeJobError.hidden = false;
      el.activeJobMeta.textContent = `${formatTime(job.start_seconds)} → ${formatTime(job.end_seconds)}`;
    } else {
      clearClipPreviewMedia();
      el.activeJobBadge.textContent =
        job.status === "downloading"
          ? "Downloading"
          : job.status === "processing"
          ? "Encoding"
          : job.status === "queued"
          ? "Queued"
          : "Working";
      el.cancelJobBtn.hidden = false;
      const parts = [
        `${formatTime(job.start_seconds)} → ${formatTime(job.end_seconds)}`,
        job.output_format.toUpperCase(),
      ];
      if (job.speed) parts.push(job.speed);
      if (job.eta) parts.push(`ETA ${job.eta}`);
      el.activeJobMeta.textContent = parts.join(" · ");
    }
  }

  async function refreshHistory() {
    try {
      const res = await apiFetch("/api/jobs");
      const data = await res.json();
      const jobs = data.jobs || [];
      if (!jobs.length) {
        el.historySection.hidden = true;
        return;
      }
      el.historySection.hidden = false;
      el.historyList.innerHTML = "";
      jobs.forEach((job) => {
        const item = document.createElement("div");
        item.className = "history-item";

        const info = document.createElement("div");
        info.className = "history-info";

        const titleRow = document.createElement("div");
        titleRow.className = "history-title-row";

        const badge = document.createElement("span");
        badge.className = `history-status-pill ${job.status}`;
        badge.textContent =
          job.status === "done"
            ? "Ready"
            : job.status === "error"
            ? "Failed"
            : job.status === "cancelled"
            ? "Cancelled"
            : job.status;

        const title = document.createElement("div");
        title.className = "history-title";
        title.textContent = job.title || job.video_id;

        titleRow.appendChild(badge);
        titleRow.appendChild(title);

        const sub = document.createElement("div");
        sub.className = "history-sub mono";
        const rangeTxt = `${formatTime(job.start_seconds)}–${formatTime(job.end_seconds)}`;
        const fmtTxt = job.output_format.toUpperCase();
        const sizeTxt = job.file_size ? formatBytes(job.file_size) : job.stage_label || job.status;
        sub.textContent = `${rangeTxt} · ${fmtTxt} · ${sizeTxt}`;

        info.appendChild(titleRow);
        info.appendChild(sub);

        const actions = document.createElement("div");
        actions.className = "history-actions";

        if (job.status === "done" && job.stream_url) {
          const playBtn = document.createElement("button");
          playBtn.type = "button";
          playBtn.className = "btn btn-subtle btn-sm";
          playBtn.textContent = "Play";
          playBtn.addEventListener("click", () => {
            state.activeJobId = job.job_id;
            renderActiveJob(job);
            el.activeJobCard.scrollIntoView({ behavior: "smooth", block: "nearest" });
            const media = el.clipPreviewWrap.querySelector("video, audio");
            media?.play?.().catch(() => {});
          });
          actions.appendChild(playBtn);
        }

        if (job.status === "done" && job.download_url) {
          const dl = document.createElement("a");
          dl.className = "btn btn-subtle btn-sm";
          dl.href = job.download_url;
          dl.setAttribute("download", job.filename || "");
          dl.textContent = "Download";
          actions.appendChild(dl);
        }

        const del = document.createElement("button");
        del.type = "button";
        del.className = "btn btn-subtle btn-sm";
        del.textContent = "Remove";
        del.addEventListener("click", async () => {
          await apiFetch(`/api/jobs/${job.job_id}`, { method: "DELETE" });
          if (state.activeJobId === job.job_id) {
            if (state.pollTimer) {
              clearInterval(state.pollTimer);
              state.pollTimer = null;
            }
            clearClipPreviewMedia();
            el.activeJobCard.hidden = true;
            state.activeJobId = null;
          }
          refreshHistory();
        });
        actions.appendChild(del);

        item.appendChild(info);
        item.appendChild(actions);
        el.historyList.appendChild(item);
      });
    } catch {
      // ignore
    }
  }

  // --- Event bindings ---
  el.urlForm.addEventListener("submit", (e) => {
    e.preventDefault();
    loadVideo(el.urlInput.value);
  });

  el.urlInput.addEventListener("input", () => {
    el.clearUrlBtn.hidden = !el.urlInput.value;
  });

  el.clearUrlBtn.addEventListener("click", () => {
    el.urlInput.value = "";
    el.clearUrlBtn.hidden = true;
    showGlobalError("");
    showTimestampError("");
    el.urlInput.focus();
  });

  el.pasteUrlBtn.addEventListener("click", async () => {
    try {
      const text = await navigator.clipboard.readText();
      if (text) {
        el.urlInput.value = text.trim();
        el.clearUrlBtn.hidden = false;
        loadVideo(text.trim());
      }
    } catch {
      el.urlInput.focus();
      showGlobalError("Clipboard permission blocked — press Ctrl+V inside the URL box.");
    }
  });

  el.startInput.addEventListener("change", () => {
    const parsed = parseTime(el.startInput.value);
    if (parsed === null) {
      showTimestampError("Invalid start timestamp. Use MM:SS, HH:MM:SS, or seconds.");
      return;
    }
    state.startSec = parsed;
    updateRangeUI({ skipInputs: true });
    if (state.playerReady) state.player.seekTo?.(state.startSec, true);
  });

  el.endInput.addEventListener("change", () => {
    const parsed = parseTime(el.endInput.value);
    if (parsed === null) {
      showTimestampError("Invalid end timestamp. Use MM:SS, HH:MM:SS, or seconds.");
      return;
    }
    state.endSec = parsed;
    updateRangeUI({ skipInputs: true });
  });

  document.querySelectorAll(".nudge-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.target;
      const delta = Number(btn.dataset.delta || 0);
      if (target === "start") {
        setStart(state.startSec + delta, true);
      } else {
        setEnd(state.endSec + delta, false);
      }
    });
  });

  el.setStartFromPlayerBtn.addEventListener("click", () => {
    if (!state.playerReady) return;
    const cur = Number(state.player.getCurrentTime?.() || 0);
    setStart(cur, false);
  });

  el.setEndFromPlayerBtn.addEventListener("click", () => {
    if (!state.playerReady) return;
    const cur = Number(state.player.getCurrentTime?.() || 0);
    setEnd(cur, false);
  });

  el.previewClipBtn.addEventListener("click", () => {
    if (!state.playerReady) return;
    if (state.previewActive) {
      state.player.pauseVideo?.();
      stopPreview();
      return;
    }
    if (!validateCurrentRange()) return;
    state.previewActive = true;
    el.previewBtnLabel.textContent = "Stop Preview";
    el.previewClipBtn.setAttribute("aria-pressed", "true");
    state.player.seekTo?.(state.startSec, true);
    state.player.playVideo?.();
  });

  el.resetRangeBtn.addEventListener("click", () => {
    if (!state.video) return;
    state.startSec = 0;
    state.endSec = state.video.duration || 30;
    updateRangeUI();
  });

  el.formatSelect.addEventListener("change", () => {
    const isAudio = ["mp3", "m4a"].includes(el.formatSelect.value);
    el.qualityGroup.style.opacity = isAudio ? "0.45" : "1";
    el.qualitySelect.disabled = isAudio;
  });

  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".seg-btn").forEach((b) => {
        b.classList.remove("active");
        b.setAttribute("aria-checked", "false");
      });
      btn.classList.add("active");
      btn.setAttribute("aria-checked", "true");
      state.cutMode = btn.dataset.mode;
    });
  });

  el.downloadClipBtn.addEventListener("click", startClipJob);

  el.cancelJobBtn.addEventListener("click", async () => {
    if (!state.activeJobId) return;
    await apiFetch(`/api/jobs/${state.activeJobId}/cancel`, { method: "POST" });
  });

  // Keyboard shortcuts
  document.addEventListener("keydown", (e) => {
    const tag = (document.activeElement?.tagName || "").toLowerCase();
    if (["input", "textarea", "select"].includes(tag) || !state.video) return;

    if (e.key.toLowerCase() === "i" && state.playerReady) {
      e.preventDefault();
      setStart(Number(state.player.getCurrentTime?.() || 0), false);
    } else if (e.key.toLowerCase() === "o" && state.playerReady) {
      e.preventDefault();
      setEnd(Number(state.player.getCurrentTime?.() || 0), false);
    } else if (e.key === " " && state.playerReady) {
      e.preventDefault();
      const st = state.player.getPlayerState?.();
      if (st === window.YT?.PlayerState?.PLAYING) {
        state.player.pauseVideo?.();
      } else {
        state.player.playVideo?.();
      }
    }
  });

  bindTimelineDrag();
  checkHealth();
  refreshHistory();

  // --- PWA: Service Worker & Install App prompt ---
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    });
  }

  let deferredInstallPrompt = null;
  const installAppBtn = document.getElementById("installAppBtn");
  const footerInstallBtn = document.getElementById("footerInstallBtn");
  async function triggerInstall() {
    if (deferredInstallPrompt) {
      deferredInstallPrompt.prompt();
      await deferredInstallPrompt.userChoice.catch(() => {});
      deferredInstallPrompt = null;
      if (installAppBtn) installAppBtn.hidden = true;
      return;
    }
    const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent) && !window.MSStream;
    if (isIOS) {
      showGlobalError("To install ClipTube on iPhone/iPad: tap Share in Safari → Add to Home Screen.");
    } else {
      showGlobalError("To install ClipTube as an app: open your browser menu → Install app / Add to Home Screen.");
    }
  }

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferredInstallPrompt = event;
    if (installAppBtn) installAppBtn.hidden = false;
  });

  if (installAppBtn) {
    installAppBtn.addEventListener("click", triggerInstall);
  }
  if (footerInstallBtn) {
    footerInstallBtn.addEventListener("click", triggerInstall);
  }

  window.addEventListener("appinstalled", () => {
    deferredInstallPrompt = null;
    if (installAppBtn) installAppBtn.hidden = true;
  });
})();
