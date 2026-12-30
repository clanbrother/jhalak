package `in`.growyourbrand.jhalak

import java.io.DataOutputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.atomic.AtomicReference

/** Sends the newest camera frame to the laptop, reconnecting until closed. */
class Sender(
    private val host: String,
    private val port: Int,
    private val token: String,
    private val onStatus: (String) -> Unit,
) {
    private val newest = AtomicReference<ByteArray?>(null)
    private val signal = Object()
    @Volatile private var closed = false
    @Volatile private var socket: Socket? = null

    private val thread = Thread {
        while (!closed) {
            try {
                Socket().use { s ->
                    socket = s
                    if (closed) return@use
                    s.connect(InetSocketAddress(host, port), 5000)
                    s.tcpNoDelay = true
                    s.soTimeout = 5000
                    val out = DataOutputStream(s.getOutputStream())
                    out.write("JHALAK1 $token\n".toByteArray())
                    out.flush()
                    val answer = ByteArray(3)
                    java.io.DataInputStream(s.getInputStream()).readFully(answer)
                    if (String(answer) != "OK\n") {
                        onStatus("Laptop refused this code. Scan the QR again.")
                        closed = true
                        return@use
                    }
                    onStatus("Jud gaya! Camera is live")
                    while (!closed) {
                        val frame = take() ?: continue
                        out.writeInt(frame.size)
                        out.write(frame)
                        out.flush()
                    }
                }
            } catch (e: Exception) {
                if (!closed) {
                    onStatus("Looking for your laptop. Is Jhalak open on the same Wi-Fi?")
                    try { Thread.sleep(2000) } catch (ignored: InterruptedException) { }
                }
            }
        }
    }.apply { start() }

    fun offer(jpeg: ByteArray) {
        newest.set(jpeg)
        synchronized(signal) { signal.notifyAll() }
    }

    private fun take(): ByteArray? {
        synchronized(signal) { if (newest.get() == null) signal.wait(500) }
        return newest.getAndSet(null)
    }

    fun close() {
        closed = true
        try { socket?.close() } catch (ignored: Exception) { }
        thread.interrupt()
    }
}
