package `in`.growyourbrand.jhalak

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.hardware.camera2.CaptureRequest
import android.os.SystemClock
import android.util.Range
import androidx.annotation.OptIn
import androidx.camera.camera2.interop.Camera2Interop
import androidx.camera.camera2.interop.ExperimentalCamera2Interop
import java.nio.ByteBuffer
import android.graphics.Matrix
import android.net.Uri
import android.net.wifi.WifiManager
import android.os.Binder
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.util.Size
import android.view.OrientationEventListener
import android.view.Surface
import androidx.camera.core.Camera
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleService
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.util.concurrent.Executors

data class Laptop(val hosts: List<String>, val port: Int, val token: String) {
    companion object {
        fun parse(code: String): Laptop? {
            val uri = Uri.parse(code)
            if (uri.scheme != "jhalak") return null
            val hosts = uri.getQueryParameter("h")?.split(",")?.filter { it.isNotBlank() }
            val port = uri.getQueryParameter("p")?.toIntOrNull()
            val token = uri.getQueryParameter("t")
            if (hosts.isNullOrEmpty() || port == null || port !in 1..65535 || token.isNullOrEmpty()) return null
            return Laptop(hosts, port, token)
        }
    }
}

/** Keeps the camera and the connection running while the screen is off. */
@OptIn(ExperimentalCamera2Interop::class)
class CameraService : LifecycleService() {
    inner class Local : Binder() {
        val service get() = this@CameraService
    }

    private val main = Handler(Looper.getMainLooper())
    private val frameThread = Executors.newSingleThreadExecutor()
    @Volatile private var sender: Sender? = null
    private var camera: Camera? = null
    private var analysis: ImageAnalysis? = null
    private var preview: Preview? = null
    private var surface: Preview.SurfaceProvider? = null
    private var encoder: Encoder? = null // used only on frameThread
    private var encoderFailed = false
    private var askedKey = 0L
    private var turn = Surface.ROTATION_0
    private var screenTurn = Surface.ROTATION_0
    private var wake: PowerManager.WakeLock? = null
    private var wifi: WifiManager.WifiLock? = null
    private lateinit var sensor: OrientationEventListener

    var link: Link = Link.LOST
        private set
    var state = JSONObject("""{"front":true,"smooth":true,"steady":true,"buffer":true,"overlay":true,"light":50,"zoom":0,"extra":"Growyourbrand.in"}""")
        private set
    var onChange: (() -> Unit)? = null
    /** Set for each new connection until the name card has been offered. */
    var askOverlay = false
    var cameraProblem = false
        private set

    override fun onCreate() {
        super.onCreate()
        sensor = object : OrientationEventListener(this) {
            override fun onOrientationChanged(degrees: Int) {
                if (degrees == ORIENTATION_UNKNOWN) return
                turn = when (degrees) {
                    in 60..120 -> Surface.ROTATION_270
                    in 150..210 -> Surface.ROTATION_180
                    in 240..300 -> Surface.ROTATION_90
                    in 0..30, in 330..359 -> Surface.ROTATION_0
                    else -> turn
                }
                analysis?.targetRotation = turn
            }
        }
    }

    override fun onBind(intent: Intent): IBinder {
        super.onBind(intent)
        return Local()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        super.onStartCommand(intent, flags, startId)
        val laptop = intent?.getStringExtra("laptop")?.let { Laptop.parse(it) }
        if (intent?.action == STOP) {
            // End means end: forget the laptop so opening the app does not switch the camera back on.
            getSharedPreferences("MainActivity", MODE_PRIVATE).edit().remove("laptop").apply()
        }
        if (intent?.action == STOP || laptop == null) {
            end()
            return START_NOT_STICKY
        }
        val type = if (Build.VERSION.SDK_INT >= 30) ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA else 0
        ServiceCompat.startForeground(this, 1, notification(), type)
        connect(laptop)
        return START_NOT_STICKY
    }

    private fun notification(): Notification {
        getSystemService(NotificationManager::class.java)
            .createNotificationChannel(NotificationChannel("live", "Camera in use", NotificationManager.IMPORTANCE_LOW))
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        val stop = PendingIntent.getService(this, 1, Intent(this, CameraService::class.java).setAction(STOP), PendingIntent.FLAG_IMMUTABLE)
        return NotificationCompat.Builder(this, "live")
            .setSmallIcon(R.drawable.icon)
            .setContentTitle("Jhalak is using your camera")
            .setContentText("It keeps going with the screen off.")
            .setContentIntent(open)
            .addAction(0, "End", stop)
            .setOngoing(true)
            .build()
    }

    @Suppress("DEPRECATION")
    private fun connect(laptop: Laptop) {
        sender?.close()
        link = Link.LOST
        askOverlay = true
        state.remove("h264") // until this laptop says it can play it
        if (wake == null) {
            wake = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "jhalak:live").apply { setReferenceCounted(false); acquire() }
            wifi = (applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager)
                .createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "jhalak:live").apply { acquire() }
        }
        sensor.enable()
        lateinit var mine: Sender
        mine = Sender(laptop.hosts, laptop.port, laptop.token,
            { now -> main.post { if (sender === mine) linked(now) } },
            { patch -> main.post { if (sender === mine) apply(patch) } })
        sender = mine
        startCamera()
        onChange?.invoke()
    }

    /** Rotation of the screen, so the preview stays upright. */
    fun rotate(rotation: Int) {
        screenTurn = rotation
        preview?.targetRotation = rotation
    }

    private fun linked(now: Link) {
        if (now == Link.REFUSED) end() // release the camera and locks
        link = now
        onChange?.invoke()
    }

    /** A change made on this phone: apply it here and tell the laptop. */
    fun change(key: String, value: Any) {
        val patch = JSONObject().put(key, value)
        sender?.send(patch)
        apply(patch)
    }

    fun send(patch: JSONObject) {
        sender?.send(patch)
        apply(patch)
    }

    private fun apply(patch: JSONObject) {
        val wasFront = state.optBoolean("front", true)
        val wasSteady = state.optBoolean("steady", true)
        for (key in patch.keys()) state.put(key, patch.get(key))
        if (state.optBoolean("front", true) != wasFront || state.optBoolean("steady", true) != wasSteady) startCamera() else applyCamera()
        onChange?.invoke()
    }

    /** The screen shows a preview only while it is visible. */
    fun show(provider: Preview.SurfaceProvider?) {
        surface = provider
        preview?.setSurfaceProvider(provider)
    }

    private fun applyCamera() {
        val current = camera ?: return
        current.cameraControl.setLinearZoom(state.optInt("zoom") / 100f)
        current.cameraControl.enableTorch(state.optBoolean("torch"))
    }

    private fun startCamera() {
        val future = ProcessCameraProvider.getInstance(this)
        future.addListener({
            if (sender == null) return@addListener
            val provider = future.get()
            val viewBuilder = Preview.Builder().setTargetRotation(screenTurn)
            steady(Camera2Interop.Extender(viewBuilder))
            val view = viewBuilder.build()
            view.setSurfaceProvider(surface)
            val size = ResolutionSelector.Builder()
                .setResolutionStrategy(ResolutionStrategy(Size(1280, 720), ResolutionStrategy.FALLBACK_RULE_CLOSEST_HIGHER_THEN_LOWER))
                .build()
            val framesBuilder = ImageAnalysis.Builder()
                .setResolutionSelector(size)
                .setTargetRotation(turn)
                .setOutputImageFormat(ImageAnalysis.OUTPUT_IMAGE_FORMAT_YUV_420_888)
                .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
            steady(Camera2Interop.Extender(framesBuilder))
            val frames = framesBuilder.build()
            frames.setAnalyzer(frameThread) { frame(it) }
            val which = if (state.optBoolean("front", true)) CameraSelector.DEFAULT_FRONT_CAMERA else CameraSelector.DEFAULT_BACK_CAMERA
            try {
                provider.unbindAll()
                camera = provider.bindToLifecycle(this, which, view, frames)
                preview = view
                analysis = frames
                cameraProblem = false
                applyCamera()
            } catch (e: Exception) {
                cameraProblem = true
                onChange?.invoke()
            }
        }, ContextCompat.getMainExecutor(this))
    }

    private fun frame(image: ImageProxy) {
        image.use {
            val target = sender ?: return
            if (link != Link.LIVE) return
            if (state.optBoolean("h264") && !encoderFailed) video(it, target) else picture(it, target)
        }
    }

    private fun video(image: ImageProxy, target: Sender) {
        val bitrate = if (state.optBoolean("smooth", true)) 3_000_000 else 6_000_000
        val turns = (image.imageInfo.rotationDegrees / 90).toByte()
        try {
            var current = encoder
            if (current == null || current.width != image.width || current.height != image.height || current.bitrate != bitrate) {
                current?.close()
                encoder = null
                current = Encoder(image.width, image.height, bitrate)
                encoder = current
            }
            current.encode(image) { data, key, millis ->
                val payload = ByteBuffer.allocate(5 + data.size).put(turns).putInt(millis).put(data).array()
                if (!target.offerVideo(payload, key) && SystemClock.elapsedRealtime() - askedKey > 300) {
                    askedKey = SystemClock.elapsedRealtime()
                    current.requestKeyFrame()
                }
            }
        } catch (e: Exception) {
            // This phone's encoder cannot do it: keep working with single pictures.
            encoderFailed = true
            closeEncoder()
        }
    }

    private fun picture(image: ImageProxy, target: Sender) {
        val smooth = state.optBoolean("smooth", true)
        val bitmap = image.toBitmap()
        val rotate = Matrix().apply {
            postRotate(image.imageInfo.rotationDegrees.toFloat())
            if (smooth) postScale(0.75f, 0.75f) // fewer pixels: less to compress and send
        }
        val upright = Bitmap.createBitmap(bitmap, 0, 0, bitmap.width, bitmap.height, rotate, true)
        val out = ByteArrayOutputStream()
        upright.compress(Bitmap.CompressFormat.JPEG, if (smooth) 65 else 80, out)
        target.offer(out.toByteArray())
    }

    private fun closeEncoder() {
        encoder?.close()
        encoder = null
    }

    /** Stops the camera from slowing down in dim light. */
    private fun <T> steady(options: Camera2Interop.Extender<T>) {
        if (state.optBoolean("steady", true)) {
            options.setCaptureRequestOption(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, Range(30, 30))
        }
    }

    fun end() {
        sender?.close()
        sender = null
        frameThread.execute { closeEncoder() }
        link = Link.LOST
        sensor.disable()
        camera = null
        analysis = null
        preview = null
        ProcessCameraProvider.getInstance(this).let { future ->
            future.addListener({ if (sender == null) future.get().unbindAll() }, ContextCompat.getMainExecutor(this))
        }
        wake?.let { if (it.isHeld) it.release() }
        wifi?.let { if (it.isHeld) it.release() }
        wake = null
        wifi = null
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
        onChange?.invoke()
    }

    val running get() = sender != null

    override fun onTaskRemoved(rootIntent: Intent?) {
        end()
    }

    override fun onDestroy() {
        sender?.close()
        sensor.disable()
        frameThread.shutdown()
        super.onDestroy()
    }

    companion object {
        const val STOP = "in.growyourbrand.jhalak.STOP"
    }
}
