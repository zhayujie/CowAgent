package ai.cowagent.app.control

import android.content.ComponentName
import android.content.Intent
import android.provider.Settings
import com.facebook.react.ReactPackage
import com.facebook.react.bridge.NativeModule
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.uimanager.ViewManager
import java.util.concurrent.Executors

/** Where the chat starts operating another app, once the user allowed it there. */
class CowControlModule(context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
  private val worker = Executors.newSingleThreadExecutor()

  override fun getName() = "CowControl"

  // Only APKs built with the service declared can operate other apps (see build.gradle).
  override fun getConstants(): Map<String, Any> {
    val context = reactApplicationContext
    val declared = runCatching {
      context.packageManager.getServiceInfo(ComponentName(context, CowControlService::class.java), 0)
    }.isSuccess
    return mapOf("available" to declared)
  }

  @ReactMethod
  fun isEnabled(promise: Promise) = promise.resolve(AppControl.ready())

  @ReactMethod
  fun openSettings(promise: Promise) {
    val intent = Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    runCatching { reactApplicationContext.startActivity(intent) }
    promise.resolve(null)
  }

  @ReactMethod
  fun start(app: String, promise: Promise) {
    worker.execute {
      try {
        promise.resolve(AppControl.start(reactApplicationContext, app).toString())
      } catch (e: ControlError) {
        promise.reject(e.code, e.message)
      } catch (e: Exception) {
        promise.reject("failed", e.toString())
      }
    }
  }
}

class CowControlPackage : ReactPackage {
  override fun createNativeModules(context: ReactApplicationContext): List<NativeModule> =
    listOf(CowControlModule(context))

  override fun createViewManagers(context: ReactApplicationContext): List<ViewManager<in Nothing, in Nothing>> =
    emptyList()
}
