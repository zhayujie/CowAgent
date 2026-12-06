package ai.cowagent.app.health

import android.content.Context
import android.os.Build
import android.os.SystemClock
import androidx.activity.ComponentActivity
import androidx.annotation.RequiresApi
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.PermissionController
import androidx.health.connect.client.aggregate.AggregateMetric
import androidx.health.connect.client.aggregate.AggregationResultGroupedByPeriod
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.ExerciseSessionRecord
import androidx.health.connect.client.records.HeartRateRecord
import androidx.health.connect.client.records.OxygenSaturationRecord
import androidx.health.connect.client.records.Record
import androidx.health.connect.client.records.SleepSessionRecord
import androidx.health.connect.client.records.StepsRecord
import androidx.health.connect.client.request.AggregateGroupByPeriodRequest
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.time.TimeRangeFilter
import com.facebook.react.ReactPackage
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.NativeModule
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.ReadableArray
import com.facebook.react.bridge.WritableArray
import com.facebook.react.bridge.WritableMap
import com.facebook.react.uimanager.ViewManager
import java.time.Duration
import java.time.Instant
import java.time.LocalDateTime
import java.time.Period
import java.time.ZoneId
import java.util.UUID
import kotlin.coroutines.resume
import kotlin.reflect.KClass
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext

/**
 * Reads what health apps and wearables have synced into Health Connect. Asks for access to the
 * kinds of data a request needs, through Health Connect's own screen, before reading them.
 */
class CowHealthModule(context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
  override fun getName() = "CowHealth"

  private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

  /**
   * Whether this phone can run the health tool at all. False when Health Connect is missing
   * (common on Android 13 and below without the Play Store app), so the app never offers it.
   */
  override fun getConstants(): Map<String, Any> =
    mapOf("available" to (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P &&
      HealthConnectClient.getSdkStatus(reactApplicationContext) == HealthConnectClient.SDK_AVAILABLE))

  /** `types` from steps, sleep, heart_rate, oxygen, exercise; `start` and `end` are local midnights in epoch ms. */
  @ReactMethod
  fun read(types: ReadableArray, start: Double, end: Double, promise: Promise) {
    val wanted = (0 until types.size()).mapNotNull { types.getString(it) }.filter { it in TYPES }
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.P ||
      HealthConnectClient.getSdkStatus(reactApplicationContext) != HealthConnectClient.SDK_AVAILABLE
    ) {
      promise.reject(
        "health_unavailable",
        "Health Connect is not available on this phone. On Android 14 and later it is built in; " +
          "earlier versions need the Health Connect app from the Play Store.",
      )
      return
    }
    scope.launch {
      try {
        promise.resolve(HealthReader(reactApplicationContext).read(wanted, start.toLong(), end.toLong(), ::askAccess))
      } catch (e: HealthFailure) {
        promise.reject(e.code, e.message, e)
      } catch (e: Exception) {
        promise.reject("failed", e.message, e)
      }
    }
  }

  private suspend fun askAccess(permissions: Set<String>): Set<String> = withContext(Dispatchers.Main) {
    val activity = reactApplicationContext.currentActivity as? ComponentActivity
      ?: throw HealthFailure("app_inactive", "The app is not on screen.")
    suspendCancellableCoroutine { cont ->
      val launcher = activity.activityResultRegistry.register(
        "cow-health-${UUID.randomUUID()}",
        PermissionController.createRequestPermissionResultContract(),
      ) { granted -> if (cont.isActive) cont.resume(granted) }
      cont.invokeOnCancellation { launcher.unregister() }
      launcher.launch(permissions)
    }
  }

  override fun invalidate() {
    scope.cancel()
    super.invalidate()
  }

  companion object {
    val TYPES = setOf("steps", "sleep", "heart_rate", "oxygen", "exercise")
  }
}

class HealthFailure(val code: String, message: String) : Exception(message)

@RequiresApi(Build.VERSION_CODES.P)
private class HealthReader(private val context: Context) {
  private val zone = ZoneId.systemDefault()
  private val sources = mutableSetOf<String>()

  suspend fun read(types: List<String>, startMs: Long, endMs: Long, ask: suspend (Set<String>) -> Set<String>): WritableMap {
    when (HealthConnectClient.getSdkStatus(context)) {
      HealthConnectClient.SDK_AVAILABLE -> Unit
      HealthConnectClient.SDK_UNAVAILABLE_PROVIDER_UPDATE_REQUIRED -> throw HealthFailure(
        "health_unavailable",
        "Health Connect is not installed or needs an update on this phone. Before Android 14 it is a separate app.",
      )
      else -> throw HealthFailure("health_unavailable", "Health Connect is not available on this phone.")
    }
    val client = HealthConnectClient.getOrCreate(context)
    val needed = types.associateWith { HealthPermission.getReadPermission(RECORDS.getValue(it)) }
    var granted = client.permissionController.getGrantedPermissions()
    if (!granted.containsAll(needed.values)) {
      val asked = SystemClock.elapsedRealtime()
      granted = granted + ask(needed.values.toSet())
      val allowed = needed.filterValues { it in granted }.keys
      if (allowed.isEmpty()) {
        // Health Connect stops showing its screen to an app turned down twice, and answers at once.
        val answeredAtOnce = SystemClock.elapsedRealtime() - asked < NO_SCREEN_MS
        throw HealthFailure(
          if (answeredAtOnce) "health_blocked" else "permission_denied",
          if (answeredAtOnce) "Access to this data is off for the app. The user can allow it in Health Connect, under App permissions, then ask again."
          else "The user did not allow access to this data.",
        )
      }
    }

    val range = TimeRangeFilter.between(local(startMs), local(endMs))
    val out = Arguments.createMap()
    val denied = Arguments.createArray()
    for (type in types) {
      if (needed.getValue(type) !in granted) {
        denied.pushString(type)
        continue
      }
      when (type) {
        "steps" -> out.putArray("steps", steps(client, range, startMs, endMs))
        "heart_rate" -> out.putArray("heartRate", daily(client, range, setOf(HeartRateRecord.BPM_AVG, HeartRateRecord.BPM_MIN, HeartRateRecord.BPM_MAX)) { result, map ->
          result[HeartRateRecord.BPM_AVG]?.let { map.putDouble("avg", it.toDouble()) }
          result[HeartRateRecord.BPM_MIN]?.let { map.putDouble("min", it.toDouble()) }
          result[HeartRateRecord.BPM_MAX]?.let { map.putDouble("max", it.toDouble()) }
        })
        "oxygen" -> out.putArray("oxygen", oxygen(client, startMs, endMs))
        "sleep" -> out.putArray("sleep", sleep(client, startMs, endMs))
        "exercise" -> out.putArray("exercise", exercise(client, startMs, endMs))
      }
    }
    out.putArray("denied", denied)
    out.putArray("sources", Arguments.createArray().apply { sources.map(::appLabel).sorted().forEach(::pushString) })
    return out
  }

  /** One entry a day that has data, with what [fill] takes from that day's totals. */
  private suspend fun daily(
    client: HealthConnectClient,
    range: TimeRangeFilter,
    metrics: Set<AggregateMetric<*>>,
    fill: (androidx.health.connect.client.aggregate.AggregationResult, WritableMap) -> Unit,
  ): WritableArray {
    val days = Arguments.createArray()
    val groups: List<AggregationResultGroupedByPeriod> =
      client.aggregateGroupByPeriod(AggregateGroupByPeriodRequest(metrics, range, Period.ofDays(1)))
    for (group in groups) {
      val map = Arguments.createMap()
      fill(group.result, map)
      if (!map.toHashMap().isEmpty()) {
        map.putDouble("day", group.startTime.atZone(zone).toInstant().toEpochMilli().toDouble())
        days.pushMap(map)
        group.result.dataOrigins.forEach { sources.add(it.packageName) }
      }
    }
    return days
  }

  /**
   * Health Connect totals steps only from the apps in its data source priority list, which an app
   * may never have been added to. Without totals the records are counted instead, each day taking
   * the one app that counted most, since a phone and a band count the same steps.
   */
  private suspend fun steps(client: HealthConnectClient, range: TimeRangeFilter, startMs: Long, endMs: Long): WritableArray {
    val totals = daily(client, range, setOf(StepsRecord.COUNT_TOTAL)) { result, map ->
      result[StepsRecord.COUNT_TOTAL]?.let { map.putDouble("count", it.toDouble()) }
    }
    if (totals.size() > 0) return totals
    val byDay = sortedMapOf<Long, MutableMap<String, Long>>()
    for (r in records(client, StepsRecord::class, startMs, endMs)) {
      val day = r.startTime.atZone(zone).toLocalDate().atStartOfDay(zone).toInstant().toEpochMilli()
      val origin = r.metadata.dataOrigin.packageName
      byDay.getOrPut(day) { mutableMapOf() }.merge(origin, r.count, Long::plus)
    }
    return Arguments.createArray().apply {
      byDay.forEach { (day, counts) ->
        val (origin, count) = counts.maxBy { it.value }
        sources.add(origin)
        pushMap(Arguments.createMap().apply {
          putDouble("day", day.toDouble())
          putDouble("count", count.toDouble())
        })
      }
    }
  }

  private suspend fun oxygen(client: HealthConnectClient, startMs: Long, endMs: Long): WritableArray {
    val byDay = sortedMapOf<Long, MutableList<Double>>()
    for (r in records(client, OxygenSaturationRecord::class, startMs, endMs)) {
      val day = r.time.atZone(zone).toLocalDate().atStartOfDay(zone).toInstant().toEpochMilli()
      byDay.getOrPut(day) { mutableListOf() }.add(r.percentage.value)
      sources.add(r.metadata.dataOrigin.packageName)
    }
    return Arguments.createArray().apply {
      byDay.forEach { (day, values) ->
        pushMap(Arguments.createMap().apply {
          putDouble("day", day.toDouble())
          putDouble("avg", values.average())
          putDouble("min", values.min())
        })
      }
    }
  }

  /** Nights are counted on the day they end, so a night begun the evening before the range is in it. */
  private suspend fun sleep(client: HealthConnectClient, startMs: Long, endMs: Long): WritableArray {
    val nights = records(client, SleepSessionRecord::class, startMs - DAY_MS, endMs)
      .filter { it.endTime.toEpochMilli() in startMs until endMs }
      .sortedBy { it.startTime }
    return Arguments.createArray().apply {
      for (night in nights) {
        sources.add(night.metadata.dataOrigin.packageName)
        pushMap(Arguments.createMap().apply {
          putDouble("start", night.startTime.toEpochMilli().toDouble())
          putDouble("end", night.endTime.toEpochMilli().toDouble())
          val minutes = mutableMapOf<String, Double>()
          for (stage in night.stages) {
            val name = STAGES[stage.stage] ?: continue
            minutes[name] = (minutes[name] ?: 0.0) + Duration.between(stage.startTime, stage.endTime).toMillis() / 60_000.0
          }
          if (minutes.isNotEmpty()) putMap("stages", Arguments.createMap().apply { minutes.forEach { (k, v) -> putDouble(k, v) } })
        })
      }
    }
  }

  private suspend fun exercise(client: HealthConnectClient, startMs: Long, endMs: Long): WritableArray =
    Arguments.createArray().apply {
      for (s in records(client, ExerciseSessionRecord::class, startMs, endMs).sortedBy { it.startTime }) {
        sources.add(s.metadata.dataOrigin.packageName)
        pushMap(Arguments.createMap().apply {
          putDouble("start", s.startTime.toEpochMilli().toDouble())
          putDouble("end", s.endTime.toEpochMilli().toDouble())
          putString("type", EXERCISES[s.exerciseType] ?: "other")
          s.title?.takeIf { it.isNotBlank() }?.let { putString("title", it) }
        })
      }
    }

  private suspend fun <T : Record> records(client: HealthConnectClient, type: KClass<T>, startMs: Long, endMs: Long): List<T> {
    val found = mutableListOf<T>()
    var token: String? = null
    do {
      val page = client.readRecords(
        ReadRecordsRequest(
          type,
          TimeRangeFilter.between(Instant.ofEpochMilli(startMs), Instant.ofEpochMilli(endMs)),
          pageSize = PAGE_SIZE,
          pageToken = token,
        ),
      )
      found += page.records
      token = page.pageToken
    } while (!token.isNullOrEmpty() && found.size < MAX_RECORDS)
    return found
  }

  private fun local(ms: Long) = LocalDateTime.ofInstant(Instant.ofEpochMilli(ms), zone)

  /** The app's name where this app may see it, else its package name, which still says which app it is. */
  private fun appLabel(pkg: String): String = runCatching {
    val packages = context.packageManager
    packages.getApplicationLabel(packages.getApplicationInfo(pkg, 0)).toString()
  }.getOrDefault(pkg)

  companion object {
    private const val DAY_MS = 24 * 60 * 60 * 1000L
    private const val NO_SCREEN_MS = 600L
    private const val PAGE_SIZE = 1000
    private const val MAX_RECORDS = 5000

    val RECORDS: Map<String, KClass<out Record>> = mapOf(
      "steps" to StepsRecord::class,
      "sleep" to SleepSessionRecord::class,
      "heart_rate" to HeartRateRecord::class,
      "oxygen" to OxygenSaturationRecord::class,
      "exercise" to ExerciseSessionRecord::class,
    )

    private val STAGES = mapOf(
      SleepSessionRecord.STAGE_TYPE_DEEP to "deep",
      SleepSessionRecord.STAGE_TYPE_LIGHT to "light",
      SleepSessionRecord.STAGE_TYPE_REM to "rem",
      SleepSessionRecord.STAGE_TYPE_SLEEPING to "asleep",
      SleepSessionRecord.STAGE_TYPE_AWAKE to "awake",
      SleepSessionRecord.STAGE_TYPE_AWAKE_IN_BED to "awake",
      SleepSessionRecord.STAGE_TYPE_OUT_OF_BED to "awake",
    )

    private val EXERCISES = mapOf(
      ExerciseSessionRecord.EXERCISE_TYPE_WALKING to "walking",
      ExerciseSessionRecord.EXERCISE_TYPE_RUNNING to "running",
      ExerciseSessionRecord.EXERCISE_TYPE_RUNNING_TREADMILL to "treadmill",
      ExerciseSessionRecord.EXERCISE_TYPE_HIKING to "hiking",
      ExerciseSessionRecord.EXERCISE_TYPE_BIKING to "cycling",
      ExerciseSessionRecord.EXERCISE_TYPE_BIKING_STATIONARY to "indoor_cycling",
      ExerciseSessionRecord.EXERCISE_TYPE_SWIMMING_POOL to "pool_swimming",
      ExerciseSessionRecord.EXERCISE_TYPE_SWIMMING_OPEN_WATER to "open_water_swimming",
      ExerciseSessionRecord.EXERCISE_TYPE_ELLIPTICAL to "elliptical",
      ExerciseSessionRecord.EXERCISE_TYPE_ROWING_MACHINE to "rowing_machine",
      ExerciseSessionRecord.EXERCISE_TYPE_STAIR_CLIMBING to "stair_climbing",
      ExerciseSessionRecord.EXERCISE_TYPE_STRENGTH_TRAINING to "strength_training",
      ExerciseSessionRecord.EXERCISE_TYPE_WEIGHTLIFTING to "weightlifting",
      ExerciseSessionRecord.EXERCISE_TYPE_HIGH_INTENSITY_INTERVAL_TRAINING to "hiit",
      ExerciseSessionRecord.EXERCISE_TYPE_YOGA to "yoga",
      ExerciseSessionRecord.EXERCISE_TYPE_PILATES to "pilates",
      ExerciseSessionRecord.EXERCISE_TYPE_DANCING to "dancing",
      ExerciseSessionRecord.EXERCISE_TYPE_BADMINTON to "badminton",
      ExerciseSessionRecord.EXERCISE_TYPE_BASKETBALL to "basketball",
      ExerciseSessionRecord.EXERCISE_TYPE_SOCCER to "soccer",
      ExerciseSessionRecord.EXERCISE_TYPE_TENNIS to "tennis",
      ExerciseSessionRecord.EXERCISE_TYPE_TABLE_TENNIS to "table_tennis",
      ExerciseSessionRecord.EXERCISE_TYPE_SKIING to "skiing",
    )
  }
}

class CowHealthPackage : ReactPackage {
  override fun createNativeModules(context: ReactApplicationContext): List<NativeModule> =
    listOf(CowHealthModule(context))

  override fun createViewManagers(context: ReactApplicationContext): List<ViewManager<in Nothing, in Nothing>> =
    emptyList()
}
