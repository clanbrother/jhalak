package `in`.growyourbrand.jhalak

import android.media.Image
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.os.Bundle
import androidx.camera.core.ImageProxy
import java.nio.ByteBuffer

/** Compresses camera frames with the phone's H.264 hardware. Use from one thread only. */
class Encoder(val width: Int, val height: Int, val bitrate: Int) {
    private val codec = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_VIDEO_AVC)
    private val info = MediaCodec.BufferInfo()
    private var header = ByteArray(0)

    init {
        try {
            val format = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, width, height)
            format.setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatYUV420Flexible)
            format.setInteger(MediaFormat.KEY_BIT_RATE, bitrate)
            format.setInteger(MediaFormat.KEY_FRAME_RATE, 30)
            format.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1)
            format.setInteger(MediaFormat.KEY_PRIORITY, 0) // real time
            codec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
            codec.start()
        } catch (e: Exception) {
            codec.release()
            throw e
        }
    }

    fun requestKeyFrame() {
        codec.setParameters(Bundle().apply { putInt(MediaCodec.PARAMETER_KEY_REQUEST_SYNC_FRAME, 0) })
    }

    /** Feeds one frame and hands over whatever compressed frames are ready. */
    fun encode(image: ImageProxy, out: (data: ByteArray, key: Boolean, millis: Int) -> Unit) {
        val index = codec.dequeueInputBuffer(10_000)
        if (index >= 0) {
            val input = codec.getInputImage(index) ?: throw IllegalStateException("no input image")
            copy(image, input)
            codec.queueInputBuffer(index, 0, width * height * 3 / 2, image.imageInfo.timestamp / 1000, 0)
        }
        while (true) {
            val ready = codec.dequeueOutputBuffer(info, 5_000)
            if (ready == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) continue
            if (ready < 0) break
            val buffer = codec.getOutputBuffer(ready)!!
            buffer.position(info.offset)
            buffer.limit(info.offset + info.size)
            val data = ByteArray(info.size)
            buffer.get(data)
            codec.releaseOutputBuffer(ready, false)
            if (info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG != 0) {
                header = data
            } else if (data.isNotEmpty()) {
                val key = info.flags and MediaCodec.BUFFER_FLAG_KEY_FRAME != 0
                out(if (key) header + data else data, key, (info.presentationTimeUs / 1000).toInt())
            }
        }
    }

    private fun copy(from: ImageProxy, to: Image) {
        for (p in 0..2) {
            val source = from.planes[p]
            val target = to.planes[p]
            val w = if (p == 0) width else width / 2
            val h = if (p == 0) height else height / 2
            plane(source.buffer, source.rowStride, source.pixelStride, target.buffer, target.rowStride, target.pixelStride, w, h)
        }
    }

    private fun plane(src: ByteBuffer, srcRow: Int, srcStep: Int, dst: ByteBuffer, dstRow: Int, dstStep: Int, w: Int, h: Int) {
        val line = ByteArray((w - 1) * srcStep + 1)
        for (y in 0 until h) {
            src.position(y * srcRow)
            src.get(line)
            if (srcStep == 1 && dstStep == 1) {
                dst.position(y * dstRow)
                dst.put(line, 0, w)
            } else {
                for (x in 0 until w) dst.put(y * dstRow + x * dstStep, line[x * srcStep])
            }
        }
    }

    fun close() {
        try { codec.stop() } catch (ignored: Exception) { }
        codec.release()
    }
}
