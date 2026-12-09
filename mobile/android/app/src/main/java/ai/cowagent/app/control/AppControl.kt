package ai.cowagent.app.control

import ai.cowagent.app.R
import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Path
import android.graphics.Rect
import android.os.Bundle
import android.view.accessibility.AccessibilityNodeInfo
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

class ControlError(val code: String, message: String = code) : Exception(message)

/**
 * Operates one other app at a time for the phone_ui tool. A session starts only
 * from the chat, after the user allowed it for that app, and ends when the agent's
 * turn ends, the user takes over or the screen leaves that app. Payment, banking
 * and messaging apps are never operated and password fields are never read or typed.
 * The kernel calls in from Python directly, so steps keep working while the chat
 * is in the background.
 */
object AppControl {
  private const val MAX_ELEMENTS = 80
  private const val TEXT_CHARS = 80
  private const val SETTLE_MS = 900L

  // Apps the agent never operates, by package or by a name/package match. A build
  // of your own may edit or empty both; password fields stay off limits either way.
  private val REFUSED_PACKAGES = setOf(
    "com.tencent.mm", "com.tencent.mobileqq", "com.tencent.tim", "com.tencent.wework",
    "com.alibaba.android.rimet", "com.ss.android.lark",
    "com.eg.android.AlipayGphone", "com.unionpay",
    "com.taobao.taobao", "com.tmall.wireless", "com.jingdong.app.mall", "com.xunmeng.pinduoduo",
    "com.sankuai.meituan", "com.android.vending", "com.google.android.apps.walletnfcrel",
    "com.paypal.android.p2pmobile", "com.whatsapp", "org.telegram.messenger",
    "com.facebook.orca", "org.thoughtcrime.securesms",
  )
  private val REFUSED_NAME = Regex("银行|支付|钱包|证券|理财|bank|wallet|\\bpay", RegexOption.IGNORE_CASE)

  private class Session(val pkg: String, val label: String) {
    var steps = 0
    @Volatile var takenOver = false
    @Volatile var finished = false
    var nodes: List<AccessibilityNodeInfo> = emptyList()
  }

  @Volatile private var session: Session? = null

  @JvmStatic
  fun ready() = CowControlService.instance != null

  /** Whether the agent is still working in an app the user let it operate. */
  @JvmStatic
  fun active() = session?.let { !it.takenOver } ?: false

  fun start(context: Context, query: String): JSONObject {
    val service = CowControlService.instance ?: throw ControlError("control_off")
    val (pkg, label) = findApp(context, query) ?: throw ControlError("no_app")
    if (pkg == context.packageName || refused(pkg, label)) throw ControlError("refused_app")
    val launch = context.packageManager.getLaunchIntentForPackage(pkg) ?: throw ControlError("no_app")
    val s = Session(pkg, label)
    session = s
    service.overlay.show(label) { takeOver(s) }
    context.startActivity(launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    Thread.sleep(SETTLE_MS)
    return JSONObject().put("app", label)
  }

  /** The agent's turn is over: say so on the overlay and offer the way back, without leaving the app. */
  @JvmStatic
  fun done(summary: String) {
    val s = session ?: return
    session = null
    val service = CowControlService.instance ?: return
    if (s.takenOver) return
    service.overlay.done(summary.ifBlank { service.getString(R.string.control_done) }) { backToChat(service) }
  }

  fun end() {
    session = null
  }

  private fun takeOver(s: Session) {
    s.takenOver = true
    if (session === s) session = null
    CowControlService.instance?.let { it.overlay.close(it.getString(R.string.control_taken_over)) }
  }

  private fun backToChat(service: CowControlService) {
    val launch = service.packageManager.getLaunchIntentForPackage(service.packageName) ?: return
    launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT)
    runCatching { service.startActivity(launch) }
  }

  @JvmStatic
  fun call(action: String, argsJson: String): String = try {
    step(action, JSONObject(argsJson.ifBlank { "{}" })).toString()
  } catch (e: ControlError) {
    JSONObject().put("error", e.code).put("message", e.message).toString()
  } catch (e: Exception) {
    JSONObject().put("error", "failed").put("message", e.toString()).toString()
  }

  private fun step(action: String, args: JSONObject): JSONObject {
    val service = CowControlService.instance ?: throw ControlError("control_off")
    val s = session ?: throw ControlError("not_started")
    if (s.takenOver) throw ControlError("taken_over")
    if (s.finished) throw ControlError("not_started")
    if (action == "finish") {
      s.finished = true
      service.overlay.step(service.getString(R.string.control_done))
      return JSONObject().put("ok", true).put("steps", s.steps)
    }
    val root = service.rootInActiveWindow ?: throw ControlError("no_screen")
    val pkg = root.packageName?.toString()
    if (pkg != s.pkg) {
      throw ControlError("other_app", "The screen is no longer in ${s.label}. Read the screen once it is back, or finish.")
    }
    return when (action) {
      "screen" -> screen(service, s, root)
      "tap" -> tap(service, s, node(s, args))
      "type" -> type(service, s, node(s, args), args.optString("text"))
      "scroll" -> scroll(service, s, root, args.optString("direction") == "up")
      "back" -> {
        s.steps++
        service.overlay.step(service.getString(R.string.control_step_back, s.steps))
        service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)
        settled()
      }
      else -> throw ControlError("failed", "Unknown action: $action")
    }
  }

  private fun screen(service: CowControlService, s: Session, root: AccessibilityNodeInfo): JSONObject {
    service.overlay.step(service.getString(R.string.control_step_read))
    val found = mutableListOf<AccessibilityNodeInfo>()
    var scrollable = false
    fun walk(node: AccessibilityNodeInfo?) {
      if (node == null || found.size >= MAX_ELEMENTS || !node.isVisibleToUser) return
      if (node.isScrollable) scrollable = true
      if (!label(node).isNullOrBlank() || node.isEditable) found.add(node)
      for (i in 0 until node.childCount) walk(node.getChild(i))
    }
    walk(root)
    s.nodes = found
    val elements = JSONArray()
    found.forEachIndexed { i, node ->
      val e = JSONObject().put("n", i + 1).put("role", role(node))
      when {
        node.isPassword -> e.put("password", true)
        else -> label(node)?.let { e.put("text", it.take(TEXT_CHARS)) }
      }
      if (node.isEditable && !node.isPassword) node.hintText?.toString()?.takeIf { it.isNotBlank() }?.let {
        e.put("hint", it.take(TEXT_CHARS))
      }
      if (node.isCheckable) e.put("checked", node.isChecked)
      if (!node.isEnabled) e.put("disabled", true)
      elements.put(e)
    }
    return JSONObject().put("app", s.label).put("elements", elements).put("scrollable", scrollable)
  }

  private fun tap(service: CowControlService, s: Session, node: AccessibilityNodeInfo): JSONObject {
    if (node.isPassword) throw ControlError("password_field")
    val bounds = Rect().also { node.getBoundsInScreen(it) }
    s.steps++
    val name = label(node)?.take(24) ?: role(node)
    service.overlay.step(service.getString(R.string.control_step_tap, s.steps, name), bounds)
    var target: AccessibilityNodeInfo? = node
    while (target != null && !target.isClickable) target = target.parent
    val clicked = target?.performAction(AccessibilityNodeInfo.ACTION_CLICK) ?: false
    if (!clicked) gesture(service, bounds)
    return settled()
  }

  private fun type(service: CowControlService, s: Session, node: AccessibilityNodeInfo, text: String): JSONObject {
    if (node.isPassword) throw ControlError("password_field")
    if (!node.isEditable) throw ControlError("failed", "That element is not a text field.")
    val bounds = Rect().also { node.getBoundsInScreen(it) }
    s.steps++
    service.overlay.step(service.getString(R.string.control_step_type, s.steps), bounds)
    val args = Bundle().apply {
      putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
    }
    if (!node.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)) {
      throw ControlError("failed", "The text could not be entered there.")
    }
    return settled()
  }

  private fun scroll(service: CowControlService, s: Session, root: AccessibilityNodeInfo, up: Boolean): JSONObject {
    var best: AccessibilityNodeInfo? = null
    var bestArea = 0
    val r = Rect()
    fun walk(node: AccessibilityNodeInfo?) {
      if (node == null || !node.isVisibleToUser) return
      if (node.isScrollable) {
        node.getBoundsInScreen(r)
        val area = r.width() * r.height()
        if (area > bestArea) {
          best = node
          bestArea = area
        }
      }
      for (i in 0 until node.childCount) walk(node.getChild(i))
    }
    walk(root)
    val target = best ?: throw ControlError("failed", "Nothing on this screen scrolls.")
    s.steps++
    service.overlay.step(service.getString(R.string.control_step_scroll, s.steps))
    val action = if (up) AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD else AccessibilityNodeInfo.ACTION_SCROLL_FORWARD
    target.performAction(action)
    return settled()
  }

  private fun node(s: Session, args: JSONObject): AccessibilityNodeInfo {
    val n = args.optInt("element", 0)
    return s.nodes.getOrNull(n - 1)?.takeIf { it.refresh() }
      ?: throw ControlError("failed", "No element $n on the last screen. Read the screen again.")
  }

  private fun gesture(service: CowControlService, bounds: Rect) {
    val path = Path().apply { moveTo(bounds.exactCenterX(), bounds.exactCenterY()) }
    val stroke = GestureDescription.StrokeDescription(path, 0, 60)
    val latch = CountDownLatch(1)
    val callback = object : AccessibilityService.GestureResultCallback() {
      override fun onCompleted(d: GestureDescription?) = latch.countDown()
      override fun onCancelled(d: GestureDescription?) = latch.countDown()
    }
    if (service.dispatchGesture(GestureDescription.Builder().addStroke(stroke).build(), callback, null)) {
      latch.await(2, TimeUnit.SECONDS)
    }
  }

  private fun settled(): JSONObject {
    Thread.sleep(SETTLE_MS)
    return JSONObject().put("ok", true).put("next", "Read the screen to see the result.")
  }

  private fun label(node: AccessibilityNodeInfo): String? {
    if (node.isPassword) return null
    val text = node.text?.toString()?.trim()
    if (!text.isNullOrEmpty()) return text
    return node.contentDescription?.toString()?.trim()?.takeIf { it.isNotEmpty() }
  }

  private fun role(node: AccessibilityNodeInfo): String {
    val cls = node.className?.toString().orEmpty()
    return when {
      node.isEditable -> "input"
      cls.endsWith("Switch") -> "switch"
      node.isCheckable -> "checkbox"
      node.isClickable || cls.endsWith("Button") -> "button"
      cls.endsWith("ImageView") -> "image"
      else -> "text"
    }
  }

  private fun refused(pkg: String, label: String) =
    pkg in REFUSED_PACKAGES || REFUSED_NAME.containsMatchIn(label) || REFUSED_NAME.containsMatchIn(pkg)

  private fun findApp(context: Context, query: String): Pair<String, String>? {
    val pm = context.packageManager
    val intent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
    val apps = pm.queryIntentActivities(intent, PackageManager.MATCH_ALL).map {
      it.activityInfo.packageName to it.loadLabel(pm).toString()
    }.distinctBy { it.first }
    val q = query.trim().lowercase()
    return apps.firstOrNull { (pkg, label) -> pkg.lowercase() == q || label.lowercase() == q }
      ?: apps.firstOrNull { (_, label) -> label.lowercase().contains(q) }
  }
}
