package `in`.growyourbrand.jhalak

import android.Manifest
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.Matrix
import android.net.Uri
import android.os.Bundle
import android.util.Size
import android.view.WindowManager
import android.widget.Button
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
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
import java.io.ByteArrayOutputStream
import java.util.concurrent.Executors

class MainActivity : AppCompatActivity() {
    private val analysisThread = Executors.newSingleThreadExecutor()
    @Volatile private var sender: Sender? = null
    private var front = true
    private lateinit var status: TextView

    private val permission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) startCamera() else status.text = "Jhalak needs the camera permission."
    }

    private val scanner = registerForActivityResult(ScanContract()) { result ->
        val code = result.contents ?: return@registerForActivityResult
        if (parse(code) == null) {
            status.text = "That is not a Jhalak code."
        } else {
            getPreferences(MODE_PRIVATE).edit().putString("laptop", code).apply()
            connect(code)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        setContentView(R.layout.main)
        status = findViewById(R.id.status)
        status.text = "Scan the QR code on your laptop."
        findViewById<Button>(R.id.scan).setOnClickListener {
            scanner.launch(ScanOptions().setDesiredBarcodeFormats(ScanOptions.QR_CODE).setBeepEnabled(false).setOrientationLocked(false))
        }
        findViewById<Button>(R.id.flip).setOnClickListener {
            front = !front
            startCamera()
        }
        findViewById<Button>(R.id.stop).setOnClickListener {
            sender?.close()
            sender = null
            getPreferences(MODE_PRIVATE).edit().remove("laptop").apply()
            status.text = "Disconnected."
        }
    }

    override fun onStart() {
        super.onStart()
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            startCamera()
        } else {
            permission.launch(Manifest.permission.CAMERA)
        }
        getPreferences(MODE_PRIVATE).getString("laptop", null)?.let { connect(it) }
    }

    override fun onStop() {
        sender?.close()
        sender = null
        super.onStop()
    }

    override fun onDestroy() {
        analysisThread.shutdown()
        super.onDestroy()
    }

    private fun parse(code: String): Triple<String, Int, String>? {
        val uri = Uri.parse(code)
        val host = uri.host
        val token = uri.lastPathSegment
        if (uri.scheme != "jhalak" || host == null || uri.port <= 0 || token == null) return null
        return Triple(host, uri.port, token)
    }

    private fun connect(code: String) {
        val (host, port, token) = parse(code) ?: return
        sender?.close()
        status.text = "Connecting..."
        sender = Sender(host, port, token) { message -> runOnUiThread { status.text = message } }
    }

    private fun startCamera() {
        val future = ProcessCameraProvider.getInstance(this)
        future.addListener({
            val provider = future.get()
            val preview = Preview.Builder().build()
            preview.setSurfaceProvider(findViewById<PreviewView>(R.id.preview).surfaceProvider)
            val size = ResolutionSelector.Builder()
                .setResolutionStrategy(ResolutionStrategy(Size(1280, 720), ResolutionStrategy.FALLBACK_RULE_CLOSEST_HIGHER_THEN_LOWER))
                .build()
            val analysis = ImageAnalysis.Builder()
                .setResolutionSelector(size)
                .setOutputImageFormat(ImageAnalysis.OUTPUT_IMAGE_FORMAT_RGBA_8888)
                .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                .build()
            analysis.setAnalyzer(analysisThread) { send(it) }
            val camera = if (front) CameraSelector.DEFAULT_FRONT_CAMERA else CameraSelector.DEFAULT_BACK_CAMERA
            try {
                provider.unbindAll()
                provider.bindToLifecycle(this, camera, preview, analysis)
            } catch (e: Exception) {
                status.text = "Could not open this camera."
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
