package ai.cowagent.app.audio

import android.annotation.SuppressLint
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Process
import android.util.Base64
import com.facebook.react.ReactPackage
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.NativeModule
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.uimanager.ViewManager
import kotlin.math.log10
import kotlin.math.sqrt

/**
 * The microphone as raw audio while it records: 16 kHz mono 16-bit PCM, sent to
 * JS as `cowPcm` events of {data: base64, level: 0..1}.
 */
class CowPcmModule(context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
  private var recording: Recording? = null

  override fun getName() = "CowPcm"

  /** The caller has asked for the microphone permission. */
  @ReactMethod
  @Synchronized
  fun start(promise: Promise) {
    recording?.finish()
    recording = null
    try {
      recording = Recording(openMicrophone()).also { it.start() }
      promise.resolve(null)
    } catch (e: Exception) {
      promise.reject("start_failed", e)
    }
  }

  /** Resolves with the audio recorded since the last event. */
  @ReactMethod
  @Synchronized
  fun stop(promise: Promise) {
    val rest = recording?.finish()
    recording = null
    promise.resolve(rest ?: "")
  }

  @Synchronized
  override fun invalidate() {
    recording?.finish()
    recording = null
    super.invalidate()
  }

  @SuppressLint("MissingPermission")
  private fun openMicrophone(): AudioRecord {
    val format = AudioFormat.ENCODING_PCM_16BIT
    val least = AudioRecord.getMinBufferSize(SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, format)
    // Half a second of room, so a busy moment drops nothing.
    val size = maxOf(least, SAMPLE_RATE)
    val mic = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, format, size)
    if (mic.state == AudioRecord.STATE_INITIALIZED) {
      mic.startRecording()
      if (mic.recordingState == AudioRecord.RECORDSTATE_RECORDING) return mic
    }
    mic.release()
    throw IllegalStateException("The microphone is not available")
  }

  private inner class Recording(private val mic: AudioRecord) : Thread("cow-pcm") {
    @Volatile private var stopping = false
    private val piece = ByteArray(PIECE_BYTES)
    private var filled = 0

    override fun run() {
      Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO)
      while (!stopping) {
        val read = mic.read(piece, filled, piece.size - filled)
        if (read < 0) break
        filled += read
        if (filled == piece.size) {
          val event = Arguments.createMap()
          event.putString("data", Base64.encodeToString(piece, Base64.NO_WRAP))
          event.putDouble("level", level(piece))
          reactApplicationContext.emitDeviceEvent("cowPcm", event)
          filled = 0
        }
      }
    }

    fun finish(): String {
      stopping = true
      join(1000)
      runCatching { mic.stop() }
      mic.release()
      return Base64.encodeToString(piece, 0, filled - filled % 2, Base64.NO_WRAP)
    }
  }

  private companion object {
    const val SAMPLE_RATE = 16000

    /** 75 ms. A multiple of 3, so the base64 of the pieces can be joined as text. */
    const val PIECE_BYTES = 2400

    /** Loudness on the scale the file recorder uses: -60 dB is 0, full scale is 1. */
    fun level(pcm: ByteArray): Double {
      var sum = 0.0
      for (i in 0 until pcm.size - 1 step 2) {
        val sample = ((pcm[i + 1].toInt() shl 8) or (pcm[i].toInt() and 0xff)) / 32768.0
        sum += sample * sample
      }
      val db = 20 * log10(maxOf(sqrt(sum / (pcm.size / 2)), 1e-6))
      return ((db + 60) / 60).coerceIn(0.0, 1.0)
    }
  }
}

class CowPcmPackage : ReactPackage {
  override fun createNativeModules(context: ReactApplicationContext): List<NativeModule> =
    listOf(CowPcmModule(context))

  override fun createViewManagers(context: ReactApplicationContext): List<ViewManager<in Nothing, in Nothing>> =
    emptyList()
}
