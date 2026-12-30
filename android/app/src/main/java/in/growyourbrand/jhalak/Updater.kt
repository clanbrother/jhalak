package `in`.growyourbrand.jhalak

import android.content.Context
import android.content.Intent
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

const val REPO = "clanbrother/jhalak"

data class Update(val version: String, val url: String, val sha256: String)

/** Looks for a newer release on GitHub. Call from a background thread. */
object Updater {
    private fun open(url: String) = (URL(url).openConnection() as HttpURLConnection).apply {
        connectTimeout = 15000
        readTimeout = 30000
        setRequestProperty("User-Agent", "Jhalak")
    }

    private fun newer(tag: String, current: String): Boolean {
        val a = tag.removePrefix("v").split(".").map { it.toIntOrNull() ?: 0 }
        val b = current.split(".").map { it.toIntOrNull() ?: 0 }
        for (i in 0 until maxOf(a.size, b.size)) {
            val x = a.getOrElse(i) { 0 }
            val y = b.getOrElse(i) { 0 }
            if (x != y) return x > y
        }
        return false
    }

    fun check(current: String): Update? {
        val release = JSONObject(open("https://api.github.com/repos/$REPO/releases/latest").inputStream.bufferedReader().readText())
        val tag = release.getString("tag_name")
        if (!newer(tag, current)) return null
        val assets = release.getJSONArray("assets")
        for (i in 0 until assets.length()) {
            val asset = assets.getJSONObject(i)
            val url = asset.getString("browser_download_url")
            val digest = asset.optString("digest")
            if (asset.getString("name") == "Jhalak.apk" && digest.startsWith("sha256:") &&
                url.startsWith("https://github.com/$REPO/releases/download/")
            ) return Update(tag.removePrefix("v"), url, digest.removePrefix("sha256:"))
        }
        return null
    }

    /** Downloads, verifies and returns the intent that opens Android's installer. */
    fun download(context: Context, update: Update): Intent {
        val file = File(context.cacheDir, "updates").apply { mkdirs() }.resolve("Jhalak.apk")
        val digest = MessageDigest.getInstance("SHA-256")
        open(update.url).inputStream.use { input ->
            file.outputStream().use { output ->
                val buffer = ByteArray(65536)
                while (true) {
                    val count = input.read(buffer)
                    if (count < 0) break
                    digest.update(buffer, 0, count)
                    output.write(buffer, 0, count)
                }
            }
        }
        val actual = digest.digest().joinToString("") { "%02x".format(it) }
        if (actual != update.sha256) {
            file.delete()
            error("Download did not match")
        }
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", file)
        return Intent(Intent.ACTION_VIEW)
            .setDataAndType(uri, "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
    }
}
