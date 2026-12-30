package `in`.growyourbrand.jhalak

import android.Manifest
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Matrix
import android.net.Uri
import android.os.Bundle
import android.util.Size
import android.view.Surface
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.SeekBar
import android.widget.TextView
import android.widget.Toast
import android.widget.ToggleButton
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.appcompat.widget.SwitchCompat
import androidx.camera.core.Camera
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.core.content.ContextCompat
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.util.concurrent.Executors

private const val DOWNLOAD_PAGE = "https://github.com/$REPO/releases/latest"

class MainActivity : AppCompatActivity() {
    private val analysisThread = Executors.newSingleThreadExecutor()
    @Volatile private var sender: Sender? = null
    private var camera: Camera? = null
    private var analysis: ImageAnalysis? = null
    private var state = JSONObject("""{"front":true,"overlay":true,"light":50,"zoom":0,"extra":"Growyourbrand.in"}""")
    private var askOverlay = false
    private var update: Update? = null
    private var dialog: AlertDialog? = null

    private val permission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) startCamera() else text(R.id.status, "Jhalak needs the camera permission.")
    }

    private val scanner = registerForActivityResult(ScanContract()) { result ->
        val code = result.contents ?: return@registerForActivityResult
        if (parse(code) == null) {
            toast("That is not a Jhalak code.")
        } else {
            prefs().edit().putString("laptop", code).apply()
            connect(code)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        setContentView(R.layout.main)
        layoutFor(resources.configuration)
        text(R.id.link, DOWNLOAD_PAGE)
        click(R.id.share) {
            startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("text/plain")
                .putExtra(Intent.EXTRA_TEXT, "Jhalak for Windows: $DOWNLOAD_PAGE"), "Send to my laptop"))
        }
        click(R.id.copy) {
            getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("Jhalak", DOWNLOAD_PAGE))
            toast("Link copied")
        }
        click(R.id.haveIt) {
            prefs().edit().putBoolean("welcomed", true).apply()
            show(R.id.home)
        }
        click(R.id.help) { show(R.id.welcome) }
        click(R.id.scan) {
            scanner.launch(ScanOptions().setDesiredBarcodeFormats(ScanOptions.QR_CODE).setBeepEnabled(false)
                .setOrientationLocked(false).setPrompt("Point at the QR code on your laptop"))
        }
        click(R.id.stop) {
            disconnect()
            prefs().edit().remove("laptop").apply()
            show(R.id.home)
        }
        click(R.id.bell) { showUpdate() }
        click(R.id.edit) { editOverlay() }
        click(R.id.front) { change("front", true) }
        click(R.id.back) { change("front", false) }
        for ((id, key) in listOf(R.id.torch to "torch", R.id.mirror to "mirror", R.id.framing to "framing",
            R.id.touch to "touch", R.id.brb to "brb")) {
            findViewById<ToggleButton>(id).setOnClickListener { change(key, (it as ToggleButton).isChecked) }
        }
        for ((id, key) in listOf(R.id.zoom to "zoom", R.id.light to "light")) {
            findViewById<SeekBar>(id).setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(bar: SeekBar, value: Int, fromUser: Boolean) {
                    if (fromUser) change(key, value)
                }
                override fun onStartTrackingTouch(bar: SeekBar) {}
                override fun onStopTrackingTouch(bar: SeekBar) {}
            })
        }
        show(if (prefs().getBoolean("welcomed", false)) R.id.home else R.id.welcome)
        render()
        checkForUpdate()
    }

    override fun onStart() {
        super.onStart()
        val code = prefs().getString("laptop", null)
        if (code != null && sender == null) connect(code)
    }

    override fun onStop() {
        dialog?.dismiss()
        disconnect()
        super.onStop()
    }

    override fun onDestroy() {
        analysisThread.shutdown()
        super.onDestroy()
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        layoutFor(newConfig)
        analysis?.targetRotation = rotation()
    }

    @Suppress("DEPRECATION")
    private fun rotation() = windowManager.defaultDisplay?.rotation ?: Surface.ROTATION_0

    /** Preview above the controls when upright, beside them when sideways. */
    private fun layoutFor(config: Configuration) {
        val sideways = config.orientation == Configuration.ORIENTATION_LANDSCAPE
        findViewById<LinearLayout>(R.id.live).orientation = if (sideways) LinearLayout.HORIZONTAL else LinearLayout.VERTICAL
        for (id in listOf(R.id.stage, R.id.controls)) {
            val view = findViewById<View>(id)
            val params = view.layoutParams as LinearLayout.LayoutParams
            params.width = if (sideways) 0 else LinearLayout.LayoutParams.MATCH_PARENT
            params.height = if (sideways) LinearLayout.LayoutParams.MATCH_PARENT else 0
            view.layoutParams = params
        }
    }

    private fun prefs() = getPreferences(MODE_PRIVATE)
    private fun click(id: Int, action: () -> Unit) = findViewById<View>(id).setOnClickListener { action() }
    private fun text(id: Int, value: String) { findViewById<TextView>(id).text = value }
    private fun toast(message: String) = Toast.makeText(this, message, Toast.LENGTH_LONG).show()

    private fun show(screen: Int) {
        for (id in listOf(R.id.welcome, R.id.home, R.id.live)) {
            findViewById<View>(id).visibility = if (id == screen) View.VISIBLE else View.GONE
        }
    }

    private fun parse(code: String): Triple<List<String>, Int, String>? {
        val uri = Uri.parse(code)
        if (uri.scheme != "jhalak") return null
        val hosts = uri.getQueryParameter("h")?.split(",")?.filter { it.isNotBlank() }
        val port = uri.getQueryParameter("p")?.toIntOrNull()
        val token = uri.getQueryParameter("t")
        if (hosts.isNullOrEmpty() || port == null || port !in 1..65535 || token.isNullOrEmpty()) return null
        return Triple(hosts, port, token)
    }

    private fun connect(code: String) {
        val (hosts, port, token) = parse(code) ?: return
        disconnect()
        askOverlay = true
        show(R.id.live)
        text(R.id.status, "Connecting...")
        sender = Sender(hosts, port, token,
            { message -> runOnUiThread { text(R.id.status, message) } },
            { patch -> runOnUiThread { apply(patch) } })
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            startCamera()
        } else {
            permission.launch(Manifest.permission.CAMERA)
        }
    }

    private fun disconnect() {
        sender?.close()
        sender = null
        camera = null
        analysis = null
        ProcessCameraProvider.getInstance(this).let { future ->
            future.addListener({ if (sender == null) future.get().unbindAll() }, ContextCompat.getMainExecutor(this))
        }
    }

    /** A change made on this phone: apply it here and tell the laptop. */
    private fun change(key: String, value: Any) {
        val patch = JSONObject().put(key, value)
        sender?.send(patch)
        apply(patch)
    }

    /** A change from either side. */
    private fun apply(patch: JSONObject) {
        val wasFront = state.optBoolean("front", true)
        for (key in patch.keys()) state.put(key, patch.get(key))
        if (state.optBoolean("front", true) != wasFront && sender != null) startCamera() else applyCamera()
        render()
        if (askOverlay && patch.has("name") && patch.has("overlay")) {
            askOverlay = false
            editOverlay()
        }
    }

    private fun applyCamera() {
        val current = camera ?: return
        current.cameraControl.setLinearZoom(state.optInt("zoom") / 100f)
        current.cameraControl.enableTorch(state.optBoolean("torch"))
    }

    private fun render() {
        for ((id, key) in listOf(R.id.torch to "torch", R.id.mirror to "mirror", R.id.framing to "framing",
            R.id.touch to "touch", R.id.brb to "brb")) {
            findViewById<ToggleButton>(id).isChecked = state.optBoolean(key)
        }
        findViewById<SeekBar>(R.id.zoom).progress = state.optInt("zoom")
        findViewById<SeekBar>(R.id.light).progress = state.optInt("light", 50)
        findViewById<Button>(R.id.front).alpha = if (state.optBoolean("front", true)) 1f else 0.5f
        findViewById<Button>(R.id.back).alpha = if (state.optBoolean("front", true)) 0.5f else 1f
        val lines = listOf("name", "role", "extra").map { state.optString(it) }.filter { it.isNotEmpty() }
        text(R.id.card, lines.joinToString("\n"))
        findViewById<View>(R.id.card).visibility = if (state.optBoolean("overlay") && lines.isNotEmpty()) View.VISIBLE else View.GONE
        findViewById<View>(R.id.brbCover).visibility = if (state.optBoolean("brb")) View.VISIBLE else View.GONE
    }

    private fun editOverlay() {
        dialog?.dismiss()
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 16, 48, 0)
        }
        val fields = listOf("name" to "Name", "role" to "Title", "extra" to "Extra line").map { (key, hint) ->
            key to EditText(this).apply {
                setHint(hint)
                setSingleLine()
                setText(state.optString(key))
                box.addView(this)
            }
        }
        val shown = SwitchCompat(this).apply {
            text = "Show overlay"
            isChecked = state.optBoolean("overlay", true)
            box.addView(this)
        }
        dialog = AlertDialog.Builder(this)
            .setTitle("What should viewers see?")
            .setView(box)
            .setPositiveButton("Use this") { _, _ ->
                val patch = JSONObject().put("overlay", shown.isChecked)
                for ((key, field) in fields) patch.put(key, field.text.toString().take(60))
                sender?.send(patch)
                apply(patch)
            }
            .setNegativeButton("Keep as is", null)
            .show()
    }

    private fun version() = packageManager.getPackageInfo(packageName, 0).versionName ?: "0"

    private fun checkForUpdate(then: ((Boolean) -> Unit)? = null) {
        val current = version()
        Thread {
            val result = runCatching { Updater.check(current) }
            runOnUiThread {
                if (result.isSuccess) update = result.getOrNull()
                text(R.id.bell, if (update != null) "🔔 1" else "🔔")
                then?.invoke(result.isSuccess)
            }
        }.start()
    }

    private fun showUpdate() {
        checkForUpdate { reached ->
            if (isFinishing || isDestroyed) return@checkForUpdate
            val ready = update
            if (ready == null) {
                toast(if (reached) "You are up to date (v${version()})." else "Could not check for updates right now.")
            } else {
                AlertDialog.Builder(this)
                    .setTitle("Version ${ready.version} is ready")
                    .setMessage("Android will ask you to confirm Install.")
                    .setPositiveButton("Update now") { _, _ -> install(ready) }
                    .setNegativeButton("Later", null)
                    .show()
            }
        }
    }

    private fun install(ready: Update) {
        toast("Downloading the update...")
        val app = applicationContext
        Thread {
            val result = runCatching { Updater.download(app, ready) }
            runOnUiThread {
                result.onSuccess { startActivity(it) }.onFailure { toast("Update failed. Try again.") }
            }
        }.start()
    }

    private fun startCamera() {
        val future = ProcessCameraProvider.getInstance(this)
        future.addListener({
            if (sender == null) return@addListener
            val provider = future.get()
            val preview = Preview.Builder().build()
            preview.setSurfaceProvider(findViewById<PreviewView>(R.id.preview).surfaceProvider)
            val size = ResolutionSelector.Builder()
                .setResolutionStrategy(ResolutionStrategy(Size(1280, 720), ResolutionStrategy.FALLBACK_RULE_CLOSEST_HIGHER_THEN_LOWER))
                .build()
            val frames = ImageAnalysis.Builder()
                .setResolutionSelector(size)
                .setTargetRotation(rotation())
                .setOutputImageFormat(ImageAnalysis.OUTPUT_IMAGE_FORMAT_RGBA_8888)
                .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                .build()
            frames.setAnalyzer(analysisThread) { send(it) }
            val selector = if (state.optBoolean("front", true)) CameraSelector.DEFAULT_FRONT_CAMERA else CameraSelector.DEFAULT_BACK_CAMERA
            try {
                provider.unbindAll()
                camera = provider.bindToLifecycle(this, selector, preview, frames)
                analysis = frames
                applyCamera()
            } catch (e: Exception) {
                text(R.id.status, "Could not open this camera.")
            }
        }, ContextCompat.getMainExecutor(this))
    }

    private fun send(image: ImageProxy) {
        image.use {
            val target = sender ?: return
            val bitmap = it.toBitmap()
            val turn = Matrix().apply { postRotate(it.imageInfo.rotationDegrees.toFloat()) }
            val upright = Bitmap.createBitmap(bitmap, 0, 0, bitmap.width, bitmap.height, turn, true)
            val out = ByteArrayOutputStream()
            upright.compress(Bitmap.CompressFormat.JPEG, 80, out)
            target.offer(out.toByteArray())
        }
    }
}
