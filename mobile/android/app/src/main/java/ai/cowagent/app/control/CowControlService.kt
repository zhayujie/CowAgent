package ai.cowagent.app.control

import android.accessibilityservice.AccessibilityService
import android.content.Intent
import android.os.SystemClock
import android.view.accessibility.AccessibilityEvent

/**
 * The phone_ui tool's hands in other apps. The user turns it on in the system's
 * accessibility settings; until then nothing can read or touch another app.
 * It does nothing on its own: AppControl drives it, one step the agent asked
 * for at a time, inside a session the user allowed.
 */
class CowControlService : AccessibilityService() {
  lateinit var overlay: ControlOverlay
    private set

  @Volatile private var watched: String? = null

  /** When the watched app's screen last changed, in uptime milliseconds. */
  @Volatile var lastChange = 0L

  override fun onServiceConnected() {
    super.onServiceConnected()
    overlay = ControlOverlay(this)
    instance = this
  }

  override fun onAccessibilityEvent(event: AccessibilityEvent?) {
    if (event != null && watched != null && event.packageName?.toString() == watched) {
      lastChange = SystemClock.uptimeMillis()
    }
  }

  /**
   * Content changes arrive only while an app is being operated, and only that
   * app's count: listening all the time would wake the service for every app.
   */
  fun watch(pkg: String?) {
    watched = pkg
    val info = serviceInfo ?: return
    info.eventTypes = AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED or
      if (pkg != null) AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED or AccessibilityEvent.TYPE_VIEW_SCROLLED else 0
    serviceInfo = info
  }

  /**
   * Still connected to the system. Once the system lets go (the user switched it off, or it is
   * marked as failed after the app crashed) the instance can outlive the connection for a while,
   * and its overlay windows are refused.
   */
  fun connected() = runCatching { serviceInfo != null }.getOrDefault(false)

  override fun onInterrupt() = Unit

  override fun onUnbind(intent: Intent?): Boolean {
    instance = null
    AppControl.end()
    if (::overlay.isInitialized) overlay.hide()
    return super.onUnbind(intent)
  }

  companion object {
    @Volatile
    var instance: CowControlService? = null
      private set
  }
}
