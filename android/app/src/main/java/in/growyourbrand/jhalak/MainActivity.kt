package `in`.growyourbrand.jhalak

import android.Manifest
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ComponentName
import android.content.Intent
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.hardware.display.DisplayManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.PopupMenu
import android.widget.SeekBar
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.camera.view.PreviewView
import androidx.core.content.ContextCompat
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import org.json.JSONObject
import java.net.Inet4Address
import java.net.NetworkInterface

private const val DOWNLOAD_PAGE = "https://github.com/$REPO/releases/latest"

class MainActivity : AppCompatActivity() {
    private var service: CameraService? = null
    private var update: Update? = null
    private var dialog: AlertDialog? = null
    private var waitedTooLong = false
    private var wasLive = false
    private val main = Handler(Looper.getMainLooper())
    private val giveUp = Runnable { waitedTooLong = true; render() }

    private val displays = object : DisplayManager.DisplayListener {
        @Suppress("DEPRECATION")
        override fun onDisplayChanged(id: Int) { service?.rotate(windowManager.defaultDisplay.rotation) }
        override fun onDisplayAdded(id: Int) {}
        override fun onDisplayRemoved(id: Int) {}
    }

    private val binding = object : ServiceConnection {
        @Suppress("DEPRECATION")
        override fun onServiceConnected(name: ComponentName, binder: IBinder) {
            val found = (binder as CameraService.Local).service
            service = found
            found.onChange = { render() }
            found.show(findViewById<PreviewView>(R.id.preview).surfaceProvider)
            val code = prefs().getString("laptop", null)
            found.rotate(windowManager.defaultDisplay.rotation)
            if (!found.running && code != null && found.link != Link.REFUSED) {
                connect(code)
            } else {
                if (found.running && found.link != Link.LIVE) {
                    main.removeCallbacks(giveUp)
                    main.postDelayed(giveUp, 7000)
                }
                render()
            }
        }
        override fun onServiceDisconnected(name: ComponentName) { service = null }
    }

    private val permissions = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        val code = prefs().getString("laptop", null)
        if (allowed() && code != null) connect(code)
        else if (!allowed()) toast("Jhalak needs the camera permission.")
    }

    private val scanner = registerForActivityResult(ScanContract()) { result ->
        val code = result.contents ?: return@registerForActivityResult
        if (Laptop.parse(code) == null) {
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
        findViewById<PreviewView>(R.id.preview).scaleType = PreviewView.ScaleType.FIT_CENTER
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
            render()
        }
        click(R.id.menu) { menu(it) }
        click(R.id.scan) { scan() }
        click(R.id.rescan) { scan() }
        click(R.id.cancel) { forget() }
        click(R.id.stop) { forget() }
        click(R.id.bell) { showUpdate() }
        click(R.id.edit) { editOverlay() }
        click(R.id.moreButton) {
            val panel = findViewById<View>(R.id.more)
            panel.visibility = if (panel.visibility == View.VISIBLE) View.GONE else View.VISIBLE
            it.isSelected = panel.visibility == View.VISIBLE
        }
        click(R.id.flip) { service?.let { it.change("front", !it.state.optBoolean("front", true)) } }
        for ((id, key) in toggles) {
            click(id) { service?.let { it.change(key, !it.state.optBoolean(key)) } }
        }
        for ((id, key) in listOf(R.id.zoom to "zoom", R.id.light to "light")) {
            findViewById<SeekBar>(id).setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(bar: SeekBar, value: Int, fromUser: Boolean) {
                    if (fromUser) service?.change(key, value)
                }
                override fun onStartTrackingTouch(bar: SeekBar) {}
                override fun onStopTrackingTouch(bar: SeekBar) {}
            })
        }
        render()
        checkForUpdate()
    }

    private val toggles = listOf(R.id.torch to "torch", R.id.mirror to "mirror", R.id.framing to "framing",
        R.id.brb to "brb", R.id.overlay to "overlay", R.id.smooth to "smooth",
        R.id.steady to "steady", R.id.buffer to "buffer")

    @Suppress("DEPRECATION")
    override fun onStart() {
        super.onStart()
        bindService(Intent(this, CameraService::class.java), binding, BIND_AUTO_CREATE)
        getSystemService(DisplayManager::class.java).registerDisplayListener(displays, main)
    }

    override fun onStop() {
        dialog?.dismiss()
        main.removeCallbacks(giveUp)
        getSystemService(DisplayManager::class.java).unregisterDisplayListener(displays)
        service?.onChange = null
        service?.show(null)
        unbindService(binding) // the service itself keeps the camera going
        service = null
        super.onStop()
    }

    private fun prefs() = getPreferences(MODE_PRIVATE)
    private fun click(id: Int, action: (View) -> Unit) = findViewById<View>(id).setOnClickListener { action(it) }
    private fun text(id: Int, value: String) { findViewById<TextView>(id).text = value }
    private fun toast(message: String) = Toast.makeText(this, message, Toast.LENGTH_LONG).show()
    private fun visible(id: Int, on: Boolean) { findViewById<View>(id).visibility = if (on) View.VISIBLE else View.GONE }
    private fun allowed() = ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED

    private fun scan() = scanner.launch(ScanOptions().setDesiredBarcodeFormats(ScanOptions.QR_CODE).setBeepEnabled(false)
        .setOrientationLocked(false).setPrompt("Point at the QR code on your laptop"))

    private fun menu(anchor: View) {
        PopupMenu(this, anchor).apply {
            menu.add(0, 1, 0, "Get the Windows app")
            menu.add(0, 2, 1, "Forget this laptop")
            setOnMenuItemClickListener {
                forget()
                if (it.itemId == 1) {
                    prefs().edit().putBoolean("welcomed", false).apply()
                    render()
                }
                true
            }
            show()
        }
    }

    private fun connect(code: String) {
        if (!allowed()) {
            val wanted = mutableListOf(Manifest.permission.CAMERA)
            if (Build.VERSION.SDK_INT >= 33) wanted.add(Manifest.permission.POST_NOTIFICATIONS)
            permissions.launch(wanted.toTypedArray())
            return
        }
        waitedTooLong = false
        wasLive = false
        main.removeCallbacks(giveUp)
        main.postDelayed(giveUp, 7000)
        ContextCompat.startForegroundService(this, Intent(this, CameraService::class.java).putExtra("laptop", code))
    }

    private fun forget() {
        main.removeCallbacks(giveUp)
        prefs().edit().remove("laptop").apply()
        findViewById<View>(R.id.more).visibility = View.GONE
        findViewById<View>(R.id.moreButton).isSelected = false
        service?.end()
        render()
    }

    /** True when the phone has an address on the same local network as the laptop. */
    private fun sameNetwork(hosts: List<String>): Boolean = runCatching {
        val mine = NetworkInterface.getNetworkInterfaces().toList()
            .filter { it.isUp && !it.isLoopback }
            .flatMap { it.inetAddresses.toList() }
            .filterIsInstance<Inet4Address>()
            .mapNotNull { it.hostAddress?.substringBeforeLast('.') }
        hosts.any { it.substringBeforeLast('.') in mine }
    }.getOrDefault(true)

    private fun render() {
        val current = service
        val laptop = prefs().getString("laptop", null)?.let { Laptop.parse(it) }
        if (current?.link == Link.LIVE) wasLive = true
        val screen = when {
            current != null && current.running && wasLive && current.link != Link.REFUSED -> R.id.live
            laptop != null -> R.id.linking
            prefs().getBoolean("welcomed", false) -> R.id.home
            else -> R.id.welcome
        }
        for (id in listOf(R.id.welcome, R.id.home, R.id.linking, R.id.live)) visible(id, id == screen)
        if (screen == R.id.linking && laptop != null) renderLinking(current, laptop)
        if (current == null) return
        val state = current.state
        for ((id, key) in toggles) findViewById<View>(id).isSelected = state.optBoolean(key)
        findViewById<SeekBar>(R.id.zoom).progress = state.optInt("zoom")
        findViewById<SeekBar>(R.id.light).progress = state.optInt("light", 50)
        text(R.id.status, when {
            current.cameraProblem -> "Could not open this camera"
            current.link == Link.LIVE -> "Live on your laptop"
            else -> "Connection lost. Reconnecting..."
        })
        val lines = listOf("name", "role", "extra").map { state.optString(it) }.filter { it.isNotEmpty() }
        text(R.id.card, "Name card: " + lines.joinToString(" | "))
        visible(R.id.card, state.optBoolean("overlay") && lines.isNotEmpty())
        visible(R.id.brbCover, state.optBoolean("brb"))
        if (screen == R.id.live && current.askOverlay && state.has("name")) {
            current.askOverlay = false
            editOverlay()
        }
    }

    private fun renderLinking(current: CameraService?, laptop: Laptop) {
        val refused = current?.link == Link.REFUSED
        val failed = refused || waitedTooLong
        visible(R.id.spinner, !failed)
        visible(R.id.rescan, failed)
        val (title, help) = when {
            refused -> "Scan the code again" to "The laptop did not accept this code."
            !failed -> "Connecting..." to "Looking for your laptop."
            !sameNetwork(laptop.hosts) -> "Not on the same Wi-Fi" to
                "Your phone and laptop seem to be on different networks. Connect both to the same Wi-Fi, or plug in USB and turn on USB tethering, then scan again."
            else -> "Laptop is not answering" to
                "Check that Jhalak is open on the laptop and that Windows Firewall allows it on private networks."
        }
        text(R.id.linkTitle, title)
        text(R.id.linkHelp, help)
    }

    private fun editOverlay() {
        val current = service ?: return
        dialog?.dismiss()
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 16, 48, 0)
        }
        val fields = listOf("name" to "Name", "role" to "Title", "extra" to "Extra line").map { (key, hint) ->
            key to EditText(this).apply {
                setHint(hint)
                setSingleLine()
                setText(current.state.optString(key))
                box.addView(this)
            }
        }
        fun use(shown: Boolean) {
            val patch = JSONObject().put("overlay", shown)
            for ((key, field) in fields) patch.put(key, field.text.toString().take(60))
            service?.send(patch)
        }
        dialog = AlertDialog.Builder(this)
            .setTitle("What should viewers see?")
            .setView(box)
            .setPositiveButton("Show name card") { _, _ -> use(true) }
            .setNegativeButton("No name card") { _, _ -> use(false) }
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
}
