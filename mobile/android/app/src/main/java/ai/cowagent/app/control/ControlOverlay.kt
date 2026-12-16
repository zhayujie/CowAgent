package ai.cowagent.app.control

import ai.cowagent.app.R
import android.accessibilityservice.AccessibilityService
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.PixelFormat
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Handler
import android.os.Looper
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.widget.LinearLayout
import android.widget.TextView
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * What the user sees while the agent works in another app: a bar at the top that
 * names the app and the current step, with a button that takes control back, and
 * a frame around what was just touched. Once the agent is done the bar says what it
 * found and leads back to the chat. Drawn as an accessibility overlay, so it needs
 * no extra permission and stays above the app being operated.
 */
class ControlOverlay(private val service: AccessibilityService) {
  private val main = Handler(Looper.getMainLooper())
  private val windows = service.getSystemService(Context.WINDOW_SERVICE) as WindowManager
  private var bar: LinearLayout? = null
  private var title: TextView? = null
  private var step: TextView? = null
  private var button: TextView? = null
  private var dismiss: TextView? = null
  private var frame: FrameView? = null
  private val clearFrame = Runnable { frame?.target = null }
  private var backLater: Runnable? = null

  private fun dp(v: Float) = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, service.resources.displayMetrics)

  /** Puts the bar up and waits for it; false when the system refused the windows. */
  fun show(app: String, onTakeOver: () -> Unit): Boolean {
    var shown = false
    val latch = CountDownLatch(1)
    val put = Runnable {
      shown = bar != null || runCatching {
        addFrame()
        addBar()
      }.onFailure { clear() }.isSuccess
      if (shown) {
        cancelBack()
        title?.text = service.getString(R.string.control_running, app)
        step?.text = service.getString(R.string.control_step_start)
        step?.maxLines = 1
        button?.text = service.getString(R.string.control_take_over)
        button?.setOnClickListener { onTakeOver() }
        dismiss?.visibility = View.GONE
      }
      latch.countDown()
    }
    if (Looper.myLooper() == Looper.getMainLooper()) put.run() else main.post(put)
    if (latch.await(SHOW_WAIT_MS, TimeUnit.MILLISECONDS) && shown) return true
    hide()
    return false
  }

  fun step(text: String, bounds: Rect? = null) = main.post {
    step?.text = text
    main.removeCallbacks(clearFrame)
    frame?.target = bounds
    if (bounds != null) {
      main.postDelayed(clearFrame, FRAME_MS)
    }
  }

  /** The agent is done: says what it found, then goes back to the chat unless the user dismisses it to stay. */
  fun done(summary: String, onBack: () -> Unit) = main.post {
    if (bar == null) return@post
    main.removeCallbacks(clearFrame)
    frame?.target = null
    title?.text = service.getString(R.string.control_done_title)
    step?.text = summary
    step?.maxLines = 2
    val back = Runnable {
      clear()
      onBack()
    }
    button?.text = service.getString(R.string.control_back)
    button?.setOnClickListener { back.run() }
    dismiss?.visibility = View.VISIBLE
    cancelBack()
    backLater = back
    main.postDelayed(back, BACK_AFTER_MS)
  }

  private fun cancelBack() {
    backLater?.let { main.removeCallbacks(it) }
    backLater = null
  }

  /** Says how it ended for a moment, then leaves the screen to the user. */
  fun close(text: String) = main.post {
    step?.text = text
    frame?.target = null
    main.postDelayed({ hide() }, CLOSE_MS)
  }

  fun hide() = main.post { clear() }

  private fun clear() {
    main.removeCallbacks(clearFrame)
    cancelBack()
    listOfNotNull(bar, frame).forEach { runCatching { windows.removeView(it) } }
    bar = null
    title = null
    step = null
    button = null
    dismiss = null
    frame = null
  }

  private fun params(width: Int, height: Int, flags: Int) = WindowManager.LayoutParams(
    width, height,
    WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
    flags or WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
    PixelFormat.TRANSLUCENT,
  )

  private fun addFrame() {
    val view = FrameView(service, dp(3f), dp(8f))
    val lp = params(
      WindowManager.LayoutParams.MATCH_PARENT, WindowManager.LayoutParams.MATCH_PARENT,
      WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
    )
    windows.addView(view, lp)
    frame = view
  }

  private fun addBar() {
    val pad = dp(12f).toInt()
    val layout = LinearLayout(service).apply {
      orientation = LinearLayout.HORIZONTAL
      gravity = Gravity.CENTER_VERTICAL
      setPadding(pad + dp(2f).toInt(), pad, pad, pad)
      background = GradientDrawable().apply {
        setColor(Color.parseColor("#F2111827"))
        cornerRadius = dp(16f)
      }
      elevation = dp(6f)
    }
    val dot = View(service).apply {
      background = GradientDrawable().apply {
        shape = GradientDrawable.OVAL
        setColor(ACCENT)
      }
    }
    layout.addView(dot, LinearLayout.LayoutParams(dp(9f).toInt(), dp(9f).toInt()).apply { marginEnd = dp(10f).toInt() })
    val texts = LinearLayout(service).apply { orientation = LinearLayout.VERTICAL }
    title = TextView(service).apply {
      setTextColor(Color.WHITE)
      setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
      typeface = Typeface.DEFAULT_BOLD
      maxLines = 1
    }
    step = TextView(service).apply {
      setTextColor(Color.parseColor("#C9D1DC"))
      setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
      maxLines = 1
    }
    texts.addView(title)
    texts.addView(step)
    layout.addView(texts, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
      marginEnd = dp(10f).toInt()
    })
    button = TextView(service).apply {
      setTextColor(Color.parseColor("#111827"))
      setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
      typeface = Typeface.DEFAULT_BOLD
      gravity = Gravity.CENTER
      setPadding(dp(14f).toInt(), dp(7f).toInt(), dp(14f).toInt(), dp(7f).toInt())
      background = GradientDrawable().apply {
        setColor(Color.WHITE)
        cornerRadius = dp(14f)
      }
    }
    layout.addView(button)
    dismiss = TextView(service).apply {
      text = "\u2715"
      setTextColor(Color.parseColor("#9AA4B2"))
      setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
      gravity = Gravity.CENTER
      setPadding(dp(12f).toInt(), dp(6f).toInt(), dp(4f).toInt(), dp(6f).toInt())
      visibility = View.GONE
      setOnClickListener { hide() }
    }
    layout.addView(dismiss)
    val lp = params(WindowManager.LayoutParams.MATCH_PARENT, WindowManager.LayoutParams.WRAP_CONTENT, 0).apply {
      gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
      y = statusBarHeight() + dp(6f).toInt()
      width = service.resources.displayMetrics.widthPixels - dp(12f).toInt() * 2
    }
    windows.addView(layout, lp)
    bar = layout
  }

  private fun statusBarHeight(): Int {
    val id = service.resources.getIdentifier("status_bar_height", "dimen", "android")
    return if (id > 0) service.resources.getDimensionPixelSize(id) else dp(24f).toInt()
  }

  private class FrameView(context: Context, stroke: Float, private val radius: Float) : View(context) {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
      style = Paint.Style.STROKE
      strokeWidth = stroke
      color = ACCENT
    }
    private val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.argb(36, 18, 111, 252) }
    private val location = IntArray(2)

    var target: Rect? = null
      set(value) {
        field = value
        invalidate()
      }

    override fun onDraw(canvas: Canvas) {
      val r = target ?: return
      // Bounds are in screen coordinates; the window may not start at the very top.
      getLocationOnScreen(location)
      val box = RectF(r).apply { offset(-location[0].toFloat(), -location[1].toFloat()) }
      box.inset(-paint.strokeWidth, -paint.strokeWidth)
      canvas.drawRoundRect(box, radius, radius, fill)
      canvas.drawRoundRect(box, radius, radius, paint)
    }
  }

  companion object {
    private val ACCENT = Color.rgb(18, 111, 252)
    private const val FRAME_MS = 2500L
    private const val CLOSE_MS = 1800L
    private const val BACK_AFTER_MS = 2000L
    private const val SHOW_WAIT_MS = 3000L
  }
}
