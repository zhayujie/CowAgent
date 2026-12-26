package ai.cowagent.app.audio

import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import com.facebook.react.ReactPackage
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.NativeModule
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.ReadableMap
import com.facebook.react.bridge.WritableMap
import com.facebook.react.uimanager.ViewManager
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.atomic.AtomicReference
import kotlin.concurrent.thread

/**
 * Plays, as it arrives, the raw PCM the server streams for a reply it reads aloud.
 * Nothing else in the app plays PCM: the recorder player wraps MediaPlayer, which
 * needs a container whose length is only known once the clip is whole.
 */
class CowAudioModule(context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
  private val playing = AtomicReference<AudioTrack?>()
  private val connection = AtomicReference<HttpURLConnection?>()

  override fun getName() = "CowAudio"

  /**
   * Resolves once the clip was heard, with `audio_url` for replay and `streamed` true;
   * `streamed` is false when the server answered a whole clip, which the caller plays.
   * A clip stopped from JS rejects with "stopped".
   */
  @ReactMethod
  fun play(url: String, headers: ReadableMap, body: String, promise: Promise) {
    stop()
    thread(name = "cow-audio") {
      try {
        promise.resolve(hear(url, headers, body))
      } catch (e: Exception) {
        promise.reject("CowAudio", e.message, e)
      }
    }
  }

  @ReactMethod
  fun stop() {
    connection.getAndSet(null)?.disconnect()
    playing.getAndSet(null)?.let { track ->
      track.pause()
      track.release()
    }
  }

  private fun hear(url: String, headers: ReadableMap, body: String): WritableMap {
    val link = (URL(url).openConnection() as HttpURLConnection).apply {
      connectTimeout = 15_000
      readTimeout = 60_000
      requestMethod = "POST"
      doOutput = true
      setRequestProperty("Content-Type", "application/json")
      for (entry in headers.entryIterator) setRequestProperty(entry.key, entry.value.toString())
      outputStream.use { it.write(body.toByteArray()) }
    }
    connection.set(link)
    try {
      val answer = Arguments.createMap()
      // A vendor that cannot stream gets a whole clip from the same endpoint.
      val streamed = link.contentType?.substringBefore(';') == "audio/pcm"
      if (streamed) play(link)
      // A stream cut short fails on read, before it gets here.
      val audioUrl = if (streamed) link.getHeaderField("X-Audio-Url") else {
        JSONObject((link.errorStream ?: link.inputStream).bufferedReader().readText()).getString("audio_url")
      }
      answer.putString("audio_url", audioUrl)
      answer.putBoolean("streamed", streamed)
      return answer
    } finally {
      connection.compareAndSet(link, null)
      link.disconnect()
    }
  }

  private fun play(link: HttpURLConnection) {
    // "pcm;rate=24000;channels=1;bits=16"
    val format = Regex("(\\w+)=(\\d+)").findAll(link.getHeaderField("X-Audio-Format") ?: "")
      .associate { it.groupValues[1] to it.groupValues[2].toInt() }
    val rate = format["rate"] ?: 24000
    val channels = format["channels"] ?: 1
    val mask = if (channels == 1) AudioFormat.CHANNEL_OUT_MONO else AudioFormat.CHANNEL_OUT_STEREO
    val track = AudioTrack.Builder()
      .setAudioAttributes(
        AudioAttributes.Builder()
          .setUsage(AudioAttributes.USAGE_MEDIA)
          .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
          .build()
      )
      .setAudioFormat(
        AudioFormat.Builder()
          .setSampleRate(rate)
          .setChannelMask(mask)
          .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
          .build()
      )
      // Half a second in hand keeps the speech going through a slow network.
      .setBufferSizeInBytes(rate * channels * 2 / 2)
      .setTransferMode(AudioTrack.MODE_STREAM)
      .build()
    playing.set(track)
    try {
      link.inputStream.use { input ->
        val buffer = ByteArray(4096)
        var heard = false
        while (true) {
          val count = input.read(buffer)
          if (count < 0) break
          var offset = 0
          while (offset < count) {
            val written = track.write(buffer, offset, count - offset)
            if (written < 0) throw IOException("The speaker is gone")
            offset += written
          }
          if (!heard) {
            track.play()
            heard = true
          }
        }
      }
      // Returns once the samples still queued have been heard.
      track.stop()
    } finally {
      playing.compareAndSet(track, null)
      track.release()
    }
  }
}

class CowAudioPackage : ReactPackage {
  override fun createNativeModules(reactContext: ReactApplicationContext): List<NativeModule> =
    listOf(CowAudioModule(reactContext))

  override fun createViewManagers(reactContext: ReactApplicationContext): List<ViewManager<*, *>> = emptyList()
}
