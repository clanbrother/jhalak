package `in`.growyourbrand.jhalak

import org.json.JSONObject
import java.io.DataInputStream
import java.io.DataOutputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.atomic.AtomicReference

enum class Link { LIVE, LOST, REFUSED }

/** Sends frames and settings to the laptop, trying each of its addresses until closed. */
class Sender(
    private val hosts: List<String>,
    private val port: Int,
    private val token: String,
    private val onLink: (Link) -> Unit,
    private val onSettings: (JSONObject) -> Unit,
) {
    private val newest = AtomicReference<ByteArray?>(null)
    private val settings = ConcurrentLinkedQueue<ByteArray>()
    private val video = ConcurrentLinkedQueue<ByteArray>()
    @Volatile private var needKey = true
    private val signal = Object()
    @Volatile private var closed = false
    @Volatile private var socket: Socket? = null

    private val thread = Thread { run() }.apply { start() }

    private fun run() {
        var next = 0
        // 127.0.0.1 reaches the laptop when the direct cable link is on.
        val all = listOf("127.0.0.1") + hosts
        while (!closed) {
            val host = all[next % all.size]
            try {
                Socket().use { s ->
                    socket = s
                    if (closed) return
                    s.connect(InetSocketAddress(host, port), 2500)
                    s.tcpNoDelay = true
                    s.soTimeout = 5000
                    val out = DataOutputStream(s.getOutputStream())
                    val input = DataInputStream(s.getInputStream())
                    out.write("JHALAK2 $token\n".toByteArray())
                    out.flush()
                    val answer = ByteArray(3)
                    input.readFully(answer)
                    if (String(answer) != "OK\n") {
                        onLink(Link.REFUSED)
                        closed = true
                        return
                    }
                    s.soTimeout = 0
                    settings.clear() // the laptop sends its settings first
                    video.clear()
                    needKey = true
                    onLink(Link.LIVE)
                    Thread { read(s, input) }.start()
                    while (!closed && !s.isClosed) {
                        synchronized(signal) { if (newest.get() == null && settings.isEmpty() && video.isEmpty()) signal.wait(500) }
                        while (true) write(out, 'S', settings.poll() ?: break)
                        newest.getAndSet(null)?.let { write(out, 'F', it) }
                        while (true) write(out, 'V', video.poll() ?: break)
                    }
                }
            } catch (e: Exception) {
                next++
            }
            if (!closed && host != "127.0.0.1") {
                onLink(Link.LOST)
                try { Thread.sleep(1000) } catch (ignored: InterruptedException) { }
            }
        }
    }

    private fun write(out: DataOutputStream, kind: Char, payload: ByteArray) {
        out.writeByte(kind.code)
        out.writeInt(payload.size)
        out.write(payload)
        out.flush()
    }

    private fun read(s: Socket, input: DataInputStream) {
        try {
            val lines = input.bufferedReader()
            while (!closed) {
                val line = lines.readLine() ?: break
                onSettings(JSONObject(line))
            }
        } catch (ignored: Exception) {
        }
        try { s.close() } catch (ignored: Exception) { }
    }

    fun offer(jpeg: ByteArray) {
        newest.set(jpeg)
        synchronized(signal) { signal.notifyAll() }
    }

    /**
     * Queues compressed video. Every frame builds on the one before, so after a gap only a
     * key frame can restart the picture. Returns false when the caller should make one.
     */
    fun offerVideo(payload: ByteArray, key: Boolean): Boolean {
        if (video.size >= 15) { // the link cannot keep up: skip ahead
            video.clear()
            needKey = true
        }
        if (needKey && !key) return false
        needKey = false
        video.add(payload)
        synchronized(signal) { signal.notifyAll() }
        return true
    }

    fun send(patch: JSONObject) {
        settings.add(patch.toString().toByteArray())
        synchronized(signal) { signal.notifyAll() }
    }

    fun close() {
        closed = true
        try { socket?.close() } catch (ignored: Exception) { }
        thread.interrupt()
    }
}
