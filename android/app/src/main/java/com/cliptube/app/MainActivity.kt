package com.cliptube.app

import android.content.ClipboardManager
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.provider.MediaStore
import android.view.View
import android.widget.ArrayAdapter
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import com.cliptube.app.databinding.ActivityMainBinding
import com.yausername.ffmpeg.FFmpeg
import com.yausername.youtubedl_android.YoutubeDL
import com.yausername.youtubedl_android.YoutubeDLRequest
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.net.URL
import java.util.Locale
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

class MainActivity : AppCompatActivity() {

    private lateinit var binding: ActivityMainBinding
    private var engineReady = false
    private var currentUrl = ""
    private var currentTitle = "youtube_clip"
    private var currentDurationSec = 0.0
    private var startSec = 0.0
    private var endSec = 30.0
    private var syncingSlider = false
    private var lastSavedUri: Uri? = null
    private var lastSavedMime: String = "video/mp4"
    private val activeProcessId = "cliptube_job"

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)

        setupSpinners()
        setupListeners()
        initEngine()
        handleIncomingShare(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIncomingShare(intent)
    }

    private fun setupSpinners() {
        val formats = listOf("MP4", "WebM", "MP3", "M4A")
        val qualities = listOf("Best", "1080p", "720p", "480p", "360p")
        val modes = listOf("Accurate", "Fast")

        binding.formatSpinner.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item, formats)
        binding.qualitySpinner.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item, qualities)
        binding.modeSpinner.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item, modes)
        binding.qualitySpinner.setSelection(1) // 1080p default
    }

    private fun setupListeners() {
        binding.pasteBtn.setOnClickListener {
            val cm = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
            val text = cm.primaryClip?.getItemAt(0)?.coerceToText(this)?.toString()?.trim().orEmpty()
            if (text.isNotEmpty()) {
                binding.urlInput.setText(text)
                if (engineReady) loadVideo(text)
            } else {
                showError("Clipboard is empty.")
            }
        }

        binding.loadVideoBtn.setOnClickListener {
            val url = binding.urlInput.text?.toString()?.trim().orEmpty()
            loadVideo(url)
        }

        binding.updateEngineBtn.setOnClickListener {
            updateYtDlp()
        }

        binding.rangeSlider.addOnChangeListener { slider, _, fromUser ->
            if (!fromUser || syncingSlider) return@addOnChangeListener
            val vals = slider.values
            if (vals.size == 2) {
                startSec = vals[0].toDouble()
                endSec = max(startSec + 1.0, vals[1].toDouble())
                updateTimeFields()
            }
        }

        binding.startMinusBtn.setOnClickListener { adjustStart(-1.0) }
        binding.startPlusBtn.setOnClickListener { adjustStart(1.0) }
        binding.endMinusBtn.setOnClickListener { adjustEnd(-1.0) }
        binding.endPlusBtn.setOnClickListener { adjustEnd(1.0) }

        binding.downloadBtn.setOnClickListener {
            startClipDownload()
        }

        binding.cancelBtn.setOnClickListener {
            try {
                YoutubeDL.getInstance().destroyProcessById(activeProcessId)
                binding.jobStatusText.text = "Cancelled"
                binding.cancelBtn.visibility = View.GONE
                binding.downloadBtn.isEnabled = true
            } catch (_: Exception) {
            }
        }

        binding.playClipBtn.setOnClickListener {
            val uri = lastSavedUri ?: return@setOnClickListener
            val playIntent = Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(uri, lastSavedMime)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            try {
                startActivity(playIntent)
            } catch (_: Exception) {
                Toast.makeText(this, "Saved to Downloads/ClipTube", Toast.LENGTH_LONG).show()
            }
        }

        binding.shareClipBtn.setOnClickListener {
            val uri = lastSavedUri ?: return@setOnClickListener
            val shareIntent = Intent(Intent.ACTION_SEND).apply {
                type = lastSavedMime
                putExtra(Intent.EXTRA_STREAM, uri)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            startActivity(Intent.createChooser(shareIntent, "Share Clip"))
        }
    }

    private fun handleIncomingShare(intent: Intent?) {
        if (intent?.action == Intent.ACTION_SEND && intent.type == "text/plain") {
            val shared = intent.getStringExtra(Intent.EXTRA_TEXT).orEmpty()
            val urlRegex = Regex("""https?://\S+""")
            val found = urlRegex.find(shared)?.value ?: return
            binding.urlInput.setText(found)
            if (engineReady) loadVideo(found)
        }
    }

    private fun initEngine() {
        binding.initProgress.visibility = View.VISIBLE
        binding.loadVideoBtn.isEnabled = false
        binding.engineStatusText.text = "Setting up on-device video engine…"

        lifecycleScope.launch(Dispatchers.IO) {
            try {
                YoutubeDL.getInstance().init(applicationContext)
                FFmpeg.getInstance().init(applicationContext)
                withContext(Dispatchers.Main) {
                    engineReady = true
                    binding.initProgress.visibility = View.GONE
                    binding.engineStatusText.visibility = View.GONE
                    binding.loadVideoBtn.isEnabled = true
                    val incoming = binding.urlInput.text?.toString()?.trim().orEmpty()
                    if (incoming.contains("youtu")) loadVideo(incoming)
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    binding.initProgress.visibility = View.GONE
                    binding.engineStatusText.text = "Engine init failed"
                    showError("Could not initialize video engine: ${e.message}")
                }
            }
        }
    }

    private fun updateYtDlp() {
        if (!engineReady) return
        binding.updateEngineBtn.isEnabled = false
        Toast.makeText(this, "Updating yt-dlp…", Toast.LENGTH_SHORT).show()
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val status = YoutubeDL.getInstance().updateYoutubeDL(applicationContext)
                withContext(Dispatchers.Main) {
                    binding.updateEngineBtn.isEnabled = true
                    Toast.makeText(this@MainActivity, "Engine: ${status?.name ?: "Updated"}", Toast.LENGTH_LONG).show()
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    binding.updateEngineBtn.isEnabled = true
                    Toast.makeText(this@MainActivity, "Update failed: ${e.message}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    private fun loadVideo(rawUrl: String) {
        if (!engineReady) {
            showError("Engine is still starting, please wait a second.")
            return
        }
        val url = rawUrl.trim()
        if (url.isEmpty() || (!url.contains("youtube.com", true) && !url.contains("youtu.be", true))) {
            showError("Please paste a valid YouTube URL.")
            return
        }

        showError(null)
        binding.loadVideoBtn.isEnabled = false
        binding.loadVideoBtn.text = "Loading…"
        binding.studioCard.visibility = View.GONE

        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val req = YoutubeDLRequest(url).apply {
                    addOption("--no-playlist")
                }
                val info = YoutubeDL.getInstance().getInfo(req)
                val title = info.title ?: "YouTube Video"
                val uploader = info.uploader ?: "Unknown channel"
                val dur = info.duration.toDouble()
                val thumbUrl = info.thumbnail

                val bitmap = if (!thumbUrl.isNullOrBlank()) {
                    try {
                        URL(thumbUrl).openStream().use { BitmapFactory.decodeStream(it) }
                    } catch (_: Exception) {
                        null
                    }
                } else null

                withContext(Dispatchers.Main) {
                    currentUrl = url
                    currentTitle = title
                    currentDurationSec = max(2.0, dur)
                    startSec = 0.0
                    endSec = min(currentDurationSec, 30.0)

                    binding.videoTitle.text = title
                    binding.videoMeta.text = "$uploader · ${formatTime(currentDurationSec)}"
                    if (bitmap != null) {
                        binding.thumbImage.setImageBitmap(bitmap)
                    } else {
                        binding.thumbImage.setImageDrawable(null)
                    }

                    syncingSlider = true
                    binding.rangeSlider.valueFrom = 0f
                    binding.rangeSlider.valueTo = currentDurationSec.toFloat()
                    binding.rangeSlider.values = listOf(startSec.toFloat(), endSec.toFloat())
                    syncingSlider = false
                    updateTimeFields()

                    binding.studioCard.visibility = View.VISIBLE
                    binding.loadVideoBtn.isEnabled = true
                    binding.loadVideoBtn.text = "Load Video"
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    binding.loadVideoBtn.isEnabled = true
                    binding.loadVideoBtn.text = "Load Video"
                    showError(friendlyError(e.message))
                }
            }
        }
    }

    private fun startClipDownload() {
        val parsedStart = parseTimestamp(binding.startInput.text.toString())
        val parsedEnd = parseTimestamp(binding.endInput.text.toString())
        if (parsedStart == null || parsedEnd == null) {
            showError("Enter valid timestamps like MM:SS or HH:MM:SS.")
            return
        }
        if (parsedEnd <= parsedStart) {
            showError("End time must be after start time.")
            return
        }

        startSec = parsedStart
        endSec = if (currentDurationSec > 0) min(parsedEnd, currentDurationSec) else parsedEnd
        showError(null)

        val fmt = binding.formatSpinner.selectedItem.toString().lowercase(Locale.US)
        val quality = binding.qualitySpinner.selectedItem.toString().lowercase(Locale.US)
        val accurate = binding.modeSpinner.selectedItem.toString().equals("Accurate", ignoreCase = true)

        val safeTitle = sanitizeFilename(currentTitle)
        val tag = "${formatTag(startSec)}-${formatTag(endSec)}"
        val finalName = "${safeTitle}_${tag}.$fmt"

        val workDir = File(cacheDir, "clips").apply {
            if (exists()) deleteRecursively()
            mkdirs()
        }
        val outTemplate = File(workDir, "${safeTitle}_${tag}.%(ext)s").absolutePath

        binding.downloadBtn.isEnabled = false
        binding.jobCard.visibility = View.VISIBLE
        binding.doneActions.visibility = View.GONE
        binding.cancelBtn.visibility = View.VISIBLE
        binding.jobStatusText.text = "Downloading clip…"
        binding.jobPercentText.text = "0%"
        binding.jobProgressBar.progress = 0
        binding.jobDetailText.text = "${formatTime(startSec)} → ${formatTime(endSec)} · ${fmt.uppercase(Locale.US)}"

        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val request = YoutubeDLRequest(currentUrl).apply {
                    addOption("--no-playlist")
                    addOption("--download-sections", "*${formatFfmpegTime(startSec)}-${formatFfmpegTime(endSec)}")
                    if (accurate) {
                        addOption("--force-keyframes-at-cuts")
                    }
                    addOption("-f", buildFormatSelector(fmt, quality))
                    when (fmt) {
                        "mp3" -> {
                            addOption("-x")
                            addOption("--audio-format", "mp3")
                            addOption("--audio-quality", "192K")
                        }
                        "m4a" -> {
                            addOption("-x")
                            addOption("--audio-format", "m4a")
                        }
                        "webm" -> addOption("--merge-output-format", "webm")
                        else -> addOption("--merge-output-format", "mp4")
                    }
                    addOption("-o", outTemplate)
                }

                YoutubeDL.getInstance().execute(request, activeProcessId) { progress, etaInSeconds, _ ->
                    val pct = progress.coerceIn(0f, 100f).toInt()
                    runOnUiThread {
                        binding.jobProgressBar.progress = pct
                        binding.jobPercentText.text = "$pct%"
                        if (etaInSeconds > 0) {
                            binding.jobDetailText.text = "ETA ${etaInSeconds}s · ${fmt.uppercase(Locale.US)}"
                        }
                    }
                }

                val produced = workDir.listFiles()
                    ?.filter { it.isFile && it.length() > 0 && !it.name.endsWith(".part") && !it.name.endsWith(".ytdl") }
                    ?.maxByOrNull { it.lastModified() }
                    ?: throw IllegalStateException("Clip finished, but no output file was found.")

                val mime = when (fmt) {
                    "mp3" -> "audio/mpeg"
                    "m4a" -> "audio/mp4"
                    "webm" -> "video/webm"
                    else -> "video/mp4"
                }

                val savedUri = saveToDownloads(produced, finalName, mime)
                workDir.deleteRecursively()

                withContext(Dispatchers.Main) {
                    lastSavedUri = savedUri
                    lastSavedMime = mime
                    binding.jobStatusText.text = "Saved to Downloads/ClipTube"
                    binding.jobPercentText.text = "100%"
                    binding.jobProgressBar.progress = 100
                    binding.jobDetailText.text = finalName
                    binding.cancelBtn.visibility = View.GONE
                    binding.doneActions.visibility = View.VISIBLE
                    binding.downloadBtn.isEnabled = true
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    binding.cancelBtn.visibility = View.GONE
                    binding.downloadBtn.isEnabled = true
                    binding.jobStatusText.text = "Failed"
                    showError(friendlyError(e.message))
                }
            }
        }
    }

    private fun saveToDownloads(src: File, displayName: String, mimeType: String): Uri {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val values = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, displayName)
                put(MediaStore.Downloads.MIME_TYPE, mimeType)
                put(MediaStore.Downloads.RELATIVE_PATH, "${Environment.DIRECTORY_DOWNLOADS}/ClipTube")
                put(MediaStore.Downloads.IS_PENDING, 1)
            }
            val resolver = contentResolver
            val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                ?: throw IllegalStateException("Could not create file in Downloads.")
            resolver.openOutputStream(uri)?.use { out ->
                src.inputStream().use { inp -> inp.copyTo(out) }
            } ?: throw IllegalStateException("Could not write clip file.")
            values.clear()
            values.put(MediaStore.Downloads.IS_PENDING, 0)
            resolver.update(uri, values, null, null)
            uri
        } else {
            val dir = File(
                Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS),
                "ClipTube"
            ).apply { mkdirs() }
            val dst = File(dir, displayName)
            src.copyTo(dst, overwrite = true)
            Uri.fromFile(dst)
        }
    }

    private fun buildFormatSelector(fmt: String, quality: String): String {
        val maxH = if (quality == "best") null else quality.removeSuffix("p").toIntOrNull()
        return when (fmt) {
            "m4a" -> "bestaudio[ext=m4a]/bestaudio/best"
            "mp3" -> "bestaudio/best"
            "webm" -> if (maxH != null) {
                "bestvideo[height<=$maxH][ext=webm]+bestaudio[ext=webm]/bestvideo[height<=$maxH]+bestaudio/best"
            } else {
                "bestvideo[ext=webm]+bestaudio[ext=webm]/bestvideo+bestaudio/best"
            }
            else -> if (maxH != null) {
                "bestvideo[height<=$maxH][vcodec^=avc1][ext=mp4]+bestaudio[acodec^=mp4a][ext=m4a]/" +
                    "bestvideo[height<=$maxH][ext=mp4]+bestaudio[ext=m4a]/" +
                    "bestvideo[height<=$maxH]+bestaudio/best[height<=$maxH]/best"
            } else {
                "bestvideo[vcodec^=avc1][ext=mp4]+bestaudio[acodec^=mp4a][ext=m4a]/" +
                    "bestvideo[ext=mp4]+bestaudio[ext=m4a]/" +
                    "bestvideo+bestaudio/best"
            }
        }
    }

    private fun adjustStart(delta: Double) {
        if (currentDurationSec <= 0) return
        startSec = max(0.0, min(currentDurationSec - 1.0, startSec + delta))
        if (endSec <= startSec + 0.5) endSec = min(currentDurationSec, startSec + 5.0)
        syncSliderAndFields()
    }

    private fun adjustEnd(delta: Double) {
        if (currentDurationSec <= 0) return
        endSec = max(1.0, min(currentDurationSec, endSec + delta))
        if (startSec >= endSec - 0.5) startSec = max(0.0, endSec - 5.0)
        syncSliderAndFields()
    }

    private fun syncSliderAndFields() {
        syncingSlider = true
        binding.rangeSlider.values = listOf(startSec.toFloat(), endSec.toFloat())
        syncingSlider = false
        updateTimeFields()
    }

    private fun updateTimeFields() {
        binding.startInput.setText(formatTime(startSec))
        binding.endInput.setText(formatTime(endSec))
        binding.clipDurationText.text = formatTime(max(0.0, endSec - startSec))
    }

    private fun showError(msg: String?) {
        if (msg.isNullOrBlank()) {
            binding.errorText.visibility = View.GONE
            binding.errorText.text = ""
        } else {
            binding.errorText.text = msg
            binding.errorText.visibility = View.VISIBLE
        }
    }

    private fun friendlyError(raw: String?): String {
        val s = raw.orEmpty()
        val l = s.lowercase(Locale.US)
        return when {
            l.contains("drm") -> "This video is DRM-protected and cannot be downloaded."
            l.contains("private video") -> "This video is private and cannot be accessed."
            Regex("""\b(sign in|confirm your age|age[- ]?(restrict|verif|gate))\b""").containsMatchIn(l) ->
                "This video requires sign-in or age verification."
            l.contains("cancel") -> "Clip cancelled."
            s.isBlank() -> "Unable to process this video."
            else -> s.replace(Regex("""^ERROR:\s*"""), "").trim().take(240)
        }
    }

    private fun parseTimestamp(raw: String): Double? {
        val t = raw.trim()
        if (t.isEmpty()) return null
        t.toDoubleOrNull()?.let { return if (it >= 0) it else null }
        if (t.contains(":")) {
            val parts = t.split(":")
            return try {
                when (parts.size) {
                    2 -> parts[0].toLong() * 60.0 + parts[1].toDouble()
                    3 -> parts[0].toLong() * 3600.0 + parts[1].toLong() * 60.0 + parts[2].toDouble()
                    else -> null
                }?.takeIf { it >= 0 }
            } catch (_: Exception) {
                null
            }
        }
        return null
    }

    private fun formatTime(sec: Double): String {
        val total = max(0L, abs(sec).toLong())
        val h = total / 3600
        val m = (total % 3600) / 60
        val s = total % 60
        return if (h > 0) String.format(Locale.US, "%02d:%02d:%02d", h, m, s)
        else String.format(Locale.US, "%02d:%02d", m, s)
    }

    private fun formatFfmpegTime(sec: Double): String {
        val total = max(0L, sec.toLong())
        val h = total / 3600
        val m = (total % 3600) / 60
        val s = total % 60
        return String.format(Locale.US, "%02d:%02d:%02d", h, m, s)
    }

    private fun formatTag(sec: Double): String {
        val total = max(0L, sec.toLong())
        val h = total / 3600
        val m = (total % 3600) / 60
        val s = total % 60
        return if (h > 0) String.format(Locale.US, "%dh%02dm%02ds", h, m, s)
        else String.format(Locale.US, "%02dm%02ds", m, s)
    }

    private fun sanitizeFilename(title: String): String {
        val cleaned = title.replace(Regex("""[^A-Za-z0-9._ -]+"""), "").trim().replace(Regex("""\s+"""), "_")
        return cleaned.take(60).ifEmpty { "youtube_clip" }
    }
}
