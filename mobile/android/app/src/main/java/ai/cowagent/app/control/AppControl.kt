package ai.cowagent.app.control

import ai.cowagent.app.R
import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Path
import android.graphics.Rect
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.view.accessibility.AccessibilityNodeInfo
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

class ControlError(val code: String, message: String = code) : Exception(message)

/**
 * Operates one other app at a time for the phone_ui tool. A session starts only
 * from the chat, after the user allowed it for that app, and ends when the agent's
 * turn ends, the user takes over or the screen leaves that app. Password fields are
 * never read or typed. The kernel calls in from Python directly, so steps keep
 * working while the chat is in the background.
 *
 * Only operate external apps that are authorized to be operated from outside.
 */
object AppControl {
  private const val MAX_ELEMENTS = 80
  private const val TEXT_CHARS = 80
  // A step has settled once the app's screen, having changed, stays unchanged for QUIET_MS, or
  // when it has not changed within REACT_MS, or after the cap (screens with a running animation
  // never stay unchanged).
  private const val REACT_MS = 350L
  private const val QUIET_MS = 200L
  private const val SETTLE_CAP_MS = 1200L
  private const val LAUNCH_CAP_MS = 6000L
  private const val LOAD_CAP_MS = 2000L
  // A page between two screens shows little more than its back button and a title.
  private const val LOADING_MAX = 3

  private class Session(val pkg: String, val label: String) {
    var steps = 0
    /** When the latest step was sent, in uptime milliseconds: changes after it are its effect. */
    var actedAt = 0L
    @Volatile var takenOver = false
    @Volatile var finished = false
    var nodes: List<AccessibilityNodeInfo> = emptyList()
    var lastField: AccessibilityNodeInfo? = null
  }

  @Volatile private var session: Session? = null
  /** The user took the last session over: whatever comes next asks them again. */
  @Volatile private var handedBack = false

  @JvmStatic
  fun ready() = CowControlService.instance?.connected() == true

  /** Whether the agent is still working in an app the user let it operate. */
  @JvmStatic
  fun active() = session?.let { !it.takenOver } ?: false

  fun start(context: Context, query: String): JSONObject {
    val service = CowControlService.instance?.takeIf { it.connected() } ?: throw ControlError("control_off")
    val (pkg, label) = findApp(context, query) ?: throw ControlError("no_app")
    if (pkg == context.packageName) throw ControlError("self_app")
    val launch = context.packageManager.getLaunchIntentForPackage(pkg) ?: throw ControlError("no_app")
    val s = Session(pkg, label)
    // Nothing is operated unless the user can see it happen.
    if (!service.overlay.show(label) { takeOver(s) }) throw ControlError("control_off")
    handedBack = false
    session = s
    service.watch(pkg)
    context.startActivity(launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    val deadline = SystemClock.uptimeMillis() + LAUNCH_CAP_MS
    while (service.rootInActiveWindow?.packageName?.toString() != pkg && SystemClock.uptimeMillis() < deadline) {
      Thread.sleep(100)
    }
    // Settled from the moment the app is in front: it may still be drawing its first screen.
    s.actedAt = SystemClock.uptimeMillis()
    return result(service, s).put("app", label)
  }

  /** The agent's turn is over: say so on the overlay, then go back to the chat unless the user stays. */
  @JvmStatic
  fun done(summary: String) {
    val s = session ?: return
    session = null
    val service = CowControlService.instance ?: return
    service.watch(null)
    if (s.takenOver) return
    service.overlay.done(summary.ifBlank { service.getString(R.string.control_done) }) { backToChat(service) }
  }

  fun end() {
    session = null
  }

  private fun takeOver(s: Session) {
    s.takenOver = true
    handedBack = true
    if (session === s) session = null
    CowControlService.instance?.let {
      it.watch(null)
      it.overlay.close(it.getString(R.string.control_taken_over))
    }
  }

  private fun backToChat(service: CowControlService) {
    val launch = service.packageManager.getLaunchIntentForPackage(service.packageName) ?: return
    launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT)
    runCatching { service.startActivity(launch) }
  }

  @JvmStatic
  fun call(action: String, argsJson: String): String = try {
    val args = JSONObject(argsJson.ifBlank { "{}" })
    (if (action == "start") reopen(args.optString("app")) else step(action, args)).toString()
  } catch (e: ControlError) {
    JSONObject().put("error", e.code).put("message", e.message).toString()
  } catch (e: Exception) {
    JSONObject().put("error", "failed").put("message", e.toString()).toString()
  }

  /**
   * Starts another app for a conversation where the user already allowed it. The service opens
   * it itself, so this works while the chat is in the background, where no one could answer.
   */
  private fun reopen(app: String): JSONObject {
    val service = CowControlService.instance ?: throw ControlError("control_off")
    if (handedBack) throw ControlError("taken_over")
    return start(service, app)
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
    // The user looking in on the chat pauses the session; the kernel waits for them to go back.
    if (pkg == service.packageName) {
      service.overlay.step(service.getString(R.string.control_paused, s.label))
      throw ControlError("in_chat")
    }
    if (pkg != s.pkg) throw leftApp(service, s, pkg)
    s.actedAt = SystemClock.uptimeMillis()
    return when (action) {
      "screen" -> {
        service.overlay.step(service.getString(R.string.control_step_read))
        screen(s, root)
      }
      "tap" -> target(s, args)?.let { tap(service, s, it) } ?: gone(s, root, args)
      "type" -> if (args.has("element")) {
        target(s, args)?.let { type(service, s, it, args.optString("text")) } ?: gone(s, root, args)
      } else {
        type(service, s, focusedField(s, root), args.optString("text"))
      }
      "submit" -> submit(service, s, root, args)
      "scroll" -> scroll(service, s, root, args.optString("direction") == "up")
      "back" -> {
        s.steps++
        service.overlay.step(service.getString(R.string.control_step_back, s.steps))
        service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)
        result(service, s)
      }
      else -> throw ControlError("failed", "Unknown action: $action")
    }
  }

  private fun screen(s: Session, root: AccessibilityNodeInfo): JSONObject {
    val found = mutableListOf<AccessibilityNodeInfo>()
    var scrollable = false
    val screenBounds = Rect().also { root.getBoundsInScreen(it) }
    fun walk(node: AccessibilityNodeInfo?) {
      if (node == null || found.size >= MAX_ELEMENTS || !node.isVisibleToUser) return
      if (node.isScrollable) scrollable = true
      // Icon buttons have no text of their own, so they would otherwise be missing.
      val icon = node.isClickable && !hasLabel(node)
      if (!label(node).isNullOrBlank() || node.isEditable || icon) found.add(node)
      reachable(node, screenBounds).forEach { walk(it) }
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
      if (label(node).isNullOrBlank() && !node.isEditable) {
        viewId(node)?.let { e.put("id", it) }
        e.put("at", position(node, screenBounds))
      }
      if (node.isEditable && !node.isPassword) node.hintText?.toString()?.takeIf { it.isNotBlank() }?.let {
        e.put("hint", it.take(TEXT_CHARS))
      }
      if (node.isCheckable) e.put("checked", node.isChecked)
      // Options such as a size or a tab show which one is picked by being selected, not checked.
      if (node.isSelected) e.put("selected", true)
      if (node.isEditable && node.isFocused) e.put("focused", true)
      if (!node.isEnabled) e.put("disabled", true)
      elements.put(e)
    }
    return JSONObject().put("app", s.label).put("elements", elements).put("scrollable", scrollable)
  }

  /** The screen once the step has settled, so the agent sees what it did without asking again. */
  private fun result(service: CowControlService, s: Session): JSONObject {
    settle(service, s.actedAt)
    val deadline = SystemClock.uptimeMillis() + LOAD_CAP_MS
    while (true) {
      val root = service.rootInActiveWindow
        ?: return JSONObject().put("ok", true).put("next", "The screen cannot be read yet; read it again in a moment.")
      val pkg = root.packageName?.toString()
      if (pkg != s.pkg) return JSONObject().put("ok", true).put("next", leftApp(service, s, pkg).message)
      val shown = screen(s, root)
      // A page still loading lists next to nothing yet: worth a moment here rather than another turn of the agent.
      if (shown.getJSONArray("elements").length() > LOADING_MAX || SystemClock.uptimeMillis() >= deadline) return shown
      Thread.sleep(200)
    }
  }

  private fun leftApp(service: CowControlService, s: Session, pkg: String?): ControlError {
    val now = pkg?.let { appName(service, it) } ?: "another screen"
    return ControlError("other_app", "The screen is now in $now, no longer in ${s.label}. Read the screen once it is back, or finish.")
  }

  private fun appName(context: Context, pkg: String): String = runCatching {
    val pm = context.packageManager
    pm.getApplicationLabel(pm.getApplicationInfo(pkg, 0)).toString()
  }.getOrDefault(pkg)

  private fun settle(service: CowControlService, actedAt: Long) {
    while (true) {
      val now = SystemClock.uptimeMillis()
      val changed = service.lastChange
      if (now - actedAt >= SETTLE_CAP_MS) return
      if (changed < actedAt) {
        if (now - actedAt >= REACT_MS) return
      } else if (now - changed >= QUIET_MS) {
        return
      }
      Thread.sleep(30)
    }
  }

  private fun tap(service: CowControlService, s: Session, node: AccessibilityNodeInfo): JSONObject {
    if (node.isPassword) throw ControlError("password_field")
    val bounds = Rect().also { node.getBoundsInScreen(it) }
    s.steps++
    val name = label(node)?.take(24) ?: viewId(node) ?: role(node)
    service.overlay.step(service.getString(R.string.control_step_tap, s.steps, name), bounds)
    var target: AccessibilityNodeInfo? = node
    while (target != null && !target.isClickable) target = target.parent
    val clicked = target?.performAction(AccessibilityNodeInfo.ACTION_CLICK) ?: false
    if (!clicked) gesture(service, bounds)
    return result(service, s)
  }

  private fun type(service: CowControlService, s: Session, node: AccessibilityNodeInfo, text: String): JSONObject {
    if (node.isPassword) throw ControlError("password_field")
    if (!node.isEditable) throw ControlError("failed", "That element is not a text field; tap it first if it opens one.")
    val bounds = Rect().also { node.getBoundsInScreen(it) }
    s.steps++
    service.overlay.step(service.getString(R.string.control_step_type, s.steps), bounds)
    val args = Bundle().apply {
      putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
    }
    if (!node.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)) {
      throw ControlError("failed", "The text could not be entered there.")
    }
    s.lastField = node
    return result(service, s)
  }

  /** The field a search page or a reply box usually opens with the keyboard already up. */
  private fun focusedField(s: Session, root: AccessibilityNodeInfo): AccessibilityNodeInfo =
    root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)?.takeIf { it.isEditable }
      ?: s.lastField?.takeIf { it.refresh() }
      ?: throw ControlError("failed", "No text field has focus. Give the field's number, or tap one first.")

  private fun submit(service: CowControlService, s: Session, root: AccessibilityNodeInfo, args: JSONObject): JSONObject {
    val field = (if (args.has("element")) node(s, args) else null)
      ?: s.lastField?.takeIf { it.refresh() }
      ?: root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
      ?: throw ControlError("failed", "No text field to submit. Type into one first.")
    if (field.isPassword) throw ControlError("password_field")
    if (!field.isEditable) throw ControlError("failed", "That element is not a text field.")
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) {
      throw ControlError("failed", "This phone cannot press enter; tap the app's search or send button instead.")
    }
    val bounds = Rect().also { field.getBoundsInScreen(it) }
    s.steps++
    service.overlay.step(service.getString(R.string.control_step_submit, s.steps), bounds)
    // Enter goes to the field that has input focus.
    if (!field.isFocused) field.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
    if (!field.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id)) {
      throw ControlError("failed", "Enter did nothing here; tap the app's search or send button instead.")
    }
    return result(service, s)
  }

  private fun scroll(service: CowControlService, s: Session, root: AccessibilityNodeInfo, up: Boolean): JSONObject {
    var best: AccessibilityNodeInfo? = null
    var bestArea = 0
    val r = Rect()
    val screenBounds = Rect().also { root.getBoundsInScreen(it) }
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
      reachable(node, screenBounds).forEach { walk(it) }
    }
    walk(root)
    val target = best ?: throw ControlError("failed", "Nothing on this screen scrolls.")
    s.steps++
    service.overlay.step(service.getString(R.string.control_step_scroll, s.steps))
    val action = if (up) AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD else AccessibilityNodeInfo.ACTION_SCROLL_FORWARD
    target.performAction(action)
    return result(service, s)
  }

  private fun node(s: Session, args: JSONObject): AccessibilityNodeInfo =
    target(s, args) ?: throw ControlError("failed", "No element ${args.optInt("element", 0)} on the last screen. Read the screen again.")

  /** The element numbered on the last screen, or null when it has left the screen since. */
  private fun target(s: Session, args: JSONObject): AccessibilityNodeInfo? {
    val n = args.optInt("element", 0)
    val node = s.nodes.getOrNull(n - 1)
      ?: throw ControlError("failed", "No element $n on the last screen. Read the screen again.")
    return node.takeIf { it.refresh() }
  }

  /** A popup that closed by itself takes its elements along; the new screen saves a turn of reading it. */
  private fun gone(s: Session, root: AccessibilityNodeInfo, args: JSONObject): JSONObject =
    screen(s, root).put("next", "Element ${args.optInt("element", 0)} is no longer on the screen. This is the screen now.")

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

  /**
   * The children a touch can still reach. Later children draw on top, and a sheet or
   * dialog drawn inside the app's own window sits on a clickable mask that fills the
   * screen, so everything before that mask is hidden behind it.
   */
  private fun reachable(node: AccessibilityNodeInfo, screen: Rect): List<AccessibilityNodeInfo> {
    val kids = (0 until node.childCount).mapNotNull { node.getChild(it) }
    val mask = kids.indexOfLast { it.isVisibleToUser && masks(it, screen) }
    return if (mask > 0) kids.subList(mask, kids.size) else kids
  }

  private fun masks(node: AccessibilityNodeInfo, screen: Rect): Boolean {
    val r = Rect().also { node.getBoundsInScreen(it) }
    if (r.width() < screen.width() * 0.9f || r.height() < screen.height() * 0.8f) return false
    if (node.isClickable) return true
    // A plain wrapper of the same size may hold the clickable mask.
    return node.childCount == 1 && node.getChild(0)?.let { masks(it, screen) } == true
  }

  private fun label(node: AccessibilityNodeInfo): String? {
    if (node.isPassword) return null
    val text = node.text?.toString()?.trim()
    if (!text.isNullOrEmpty()) return text
    return node.contentDescription?.toString()?.trim()?.takeIf { it.isNotEmpty() }
  }

  /** Whether the node or anything inside it carries text, as a list row or a labelled button does. */
  private fun hasLabel(node: AccessibilityNodeInfo, depth: Int = 0): Boolean {
    if (!label(node).isNullOrBlank() || node.isEditable) return true
    if (depth >= 4) return false
    for (i in 0 until node.childCount) {
      val child = node.getChild(i) ?: continue
      if (hasLabel(child, depth + 1)) return true
    }
    return false
  }

  /** The developer's name for a view, e.g. "search_btn", which often says what an icon does. */
  private fun viewId(node: AccessibilityNodeInfo): String? =
    node.viewIdResourceName?.substringAfter(":id/")?.takeIf { it.isNotBlank() }?.take(40)

  private fun position(node: AccessibilityNodeInfo, screen: Rect): String {
    val r = Rect().also { node.getBoundsInScreen(it) }
    if (screen.width() <= 0 || screen.height() <= 0) return "middle"
    val y = (r.exactCenterY() - screen.top) / screen.height()
    val x = (r.exactCenterX() - screen.left) / screen.width()
    val row = if (y < 0.2f) "top" else if (y > 0.8f) "bottom" else "middle"
    val col = if (x < 0.33f) "left" else if (x > 0.67f) "right" else "center"
    return if (row == "middle" && col == "center") "middle" else "$row-$col"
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
