package ai.cowagent.app.health

import ai.cowagent.app.R
import android.os.Bundle
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity

/**
 * What the app does with health data, which Health Connect links to from its permission screen
 * and its app settings; without it Health Connect will not ask for the app at all.
 */
class HealthRationaleActivity : AppCompatActivity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    super.onCreate(savedInstanceState)
    AlertDialog.Builder(this)
      .setTitle(R.string.health_rationale_title)
      .setMessage(R.string.health_rationale_body)
      .setPositiveButton(android.R.string.ok, null)
      .setOnDismissListener { finish() }
      .show()
  }
}
