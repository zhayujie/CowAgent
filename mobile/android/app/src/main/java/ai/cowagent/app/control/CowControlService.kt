package ai.cowagent.app.control

import android.accessibilityservice.AccessibilityService
import android.content.Intent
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

  override fun onServiceConnected() {
    super.onServiceConnected()
    overlay = ControlOverlay(this)
    instance = this
  }

  override fun onAccessibilityEvent(event: AccessibilityEvent?) = Unit

  override fun onInterrupt() = Unit

  override fun onUnbind(intent: Intent?): Boolean {
    instance = null
    AppControl.end()
    overlay.hide()
    return super.onUnbind(intent)
  }

  companion object {
    @Volatile
    var instance: CowControlService? = null
      private set
  }
}
