package net.panopticon.link

import android.content.Context
import com.samsung.android.sdk.health.data.HealthDataService
import com.samsung.android.sdk.health.data.HealthDataStore
import com.samsung.android.sdk.health.data.data.AggregateOperation
import com.samsung.android.sdk.health.data.data.ChangeType
import com.samsung.android.sdk.health.data.data.Field
import com.samsung.android.sdk.health.data.data.HealthDataPoint
import com.samsung.android.sdk.health.data.error.HealthDataException
import com.samsung.android.sdk.health.data.error.ResolvablePlatformException
import com.samsung.android.sdk.health.data.permission.AccessType
import com.samsung.android.sdk.health.data.permission.Permission
import com.samsung.android.sdk.health.data.request.AggregateRequest
import com.samsung.android.sdk.health.data.request.ChangedDataRequest
import com.samsung.android.sdk.health.data.request.DataType
import com.samsung.android.sdk.health.data.request.DataTypes
import com.samsung.android.sdk.health.data.request.InstantTimeFilter
import com.samsung.android.sdk.health.data.request.LocalDateFilter
import com.samsung.android.sdk.health.data.request.LocalTimeFilter
import com.samsung.android.sdk.health.data.request.LocalTimeGroup
import com.samsung.android.sdk.health.data.request.LocalTimeGroupUnit
import com.samsung.android.sdk.health.data.request.ReadDataRequest
import org.json.JSONArray
import org.json.JSONObject
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneOffset
import kotlin.coroutines.cancellation.CancellationException

private const val PAGE = 500
private val BACKFILL_FROM: Instant = LocalDate.of(2015, 1, 1).atStartOfDay().toInstant(ZoneOffset.UTC)
private val WINDOW: Duration = Duration.ofDays(90)
private val OVERLAP: Duration = Duration.ofDays(3) // the watch and ring can deliver late

/** One kind of record: how to read it and what to send. */
private class Kind(
    val name: String,
    val type: DataType,
    val unit: String,
    val read: () -> ReadDataRequest.DualTimeBuilder<HealthDataPoint>,
    val changes: () -> ChangedDataRequest.BasicBuilder<HealthDataPoint>,
    /** returns the headline value and fills in the details */
    val fill: (HealthDataPoint, JSONObject) -> Number?,
)

private fun number(v: Number?): Double? =
    v?.toDouble()?.takeIf { it.isFinite() }?.let { Math.round(it * 1000) / 1000.0 }

private fun <T : Number> HealthDataPoint.num(field: Field<T>): Double? = number(getValue(field))

private fun series(rows: List<List<Any>>) = JSONArray().also { out -> rows.forEach { out.put(JSONArray(it)) } }

private val KINDS = listOf(
    Kind("heart_rate", DataTypes.HEART_RATE, "bpm",
        { DataTypes.HEART_RATE.readDataRequestBuilder }, { DataTypes.HEART_RATE.changedDataRequestBuilder }) { p, d ->
        d.put("min", p.num(DataType.HeartRateType.MIN_HEART_RATE))
        d.put("max", p.num(DataType.HeartRateType.MAX_HEART_RATE))
        p.getValue(DataType.HeartRateType.SERIES_DATA)?.let { list ->
            d.put("series", series(list.map {
                listOf(it.startTime.epochSecond, number(it.heartRate) ?: 0, number(it.min) ?: 0, number(it.max) ?: 0)
            }))
        }
        p.num(DataType.HeartRateType.HEART_RATE)
    },
    Kind("blood_oxygen", DataTypes.BLOOD_OXYGEN, "%",
        { DataTypes.BLOOD_OXYGEN.readDataRequestBuilder }, { DataTypes.BLOOD_OXYGEN.changedDataRequestBuilder }) { p, d ->
        d.put("min", p.num(DataType.BloodOxygenType.MIN_OXYGEN_SATURATION))
        d.put("max", p.num(DataType.BloodOxygenType.MAX_OXYGEN_SATURATION))
        p.getValue(DataType.BloodOxygenType.SERIES_DATA)?.let { list ->
            d.put("series", series(list.map { listOf(it.startTime.epochSecond, number(it.oxygenSaturation) ?: 0) }))
        }
        p.num(DataType.BloodOxygenType.OXYGEN_SATURATION)
    },
    Kind("skin_temperature", DataTypes.SKIN_TEMPERATURE, "°C",
        { DataTypes.SKIN_TEMPERATURE.readDataRequestBuilder },
        { DataTypes.SKIN_TEMPERATURE.changedDataRequestBuilder }) { p, d ->
        d.put("min", p.num(DataType.SkinTemperatureType.MIN_SKIN_TEMPERATURE))
        d.put("max", p.num(DataType.SkinTemperatureType.MAX_SKIN_TEMPERATURE))
        p.getValue(DataType.SkinTemperatureType.SERIES_DATA)?.let { list ->
            d.put("series", series(list.map { listOf(it.startTime.epochSecond, number(it.skinTemperature) ?: 0) }))
        }
        p.num(DataType.SkinTemperatureType.SKIN_TEMPERATURE)
    },
    Kind("sleep", DataTypes.SLEEP, "min",
        { DataTypes.SLEEP.readDataRequestBuilder }, { DataTypes.SLEEP.changedDataRequestBuilder }) { p, d ->
        d.put("score", p.getValue(DataType.SleepType.SLEEP_SCORE))
        val sessions = JSONArray()
        p.getValue(DataType.SleepType.SESSIONS)?.forEach { s ->
            val stages = series(s.stages.orEmpty().map {
                listOf(it.startTime.epochSecond, it.endTime.epochSecond, it.stage.name.lowercase())
            })
            sessions.put(JSONObject().put("start", s.startTime.toString()).put("end", s.endTime.toString())
                .put("stages", stages))
        }
        d.put("sessions", sessions)
        p.getValue(DataType.SleepType.DURATION)?.toMinutes()
    },
    Kind("exercise", DataTypes.EXERCISE, "min",
        { DataTypes.EXERCISE.readDataRequestBuilder }, { DataTypes.EXERCISE.changedDataRequestBuilder }) { p, d ->
        d.put("exercise", p.getValue(DataType.ExerciseType.EXERCISE_TYPE)?.name?.lowercase())
        d.put("title", p.getValue(DataType.ExerciseType.CUSTOM_TITLE))
        val sessions = JSONArray()
        var seconds = 0L
        p.getValue(DataType.ExerciseType.SESSIONS)?.forEach { s ->
            seconds += s.duration.seconds
            sessions.put(JSONObject()
                .put("start", s.startTime.toString()).put("end", s.endTime.toString())
                .put("exercise", s.exerciseType.name.lowercase())
                .put("calories_kcal", number(s.calories)).put("distance_m", number(s.distance))
                .put("count", s.count).put("mean_heart_rate", number(s.meanHeartRate))
                .put("max_heart_rate", number(s.maxHeartRate)).put("mean_speed_mps", number(s.meanSpeed))
                .put("altitude_gain_m", number(s.altitudeGain)).put("vo2_max", number(s.vo2Max)))
        }
        d.put("sessions", sessions)
        seconds / 60
    },
    Kind("body_composition", DataTypes.BODY_COMPOSITION, "kg",
        { DataTypes.BODY_COMPOSITION.readDataRequestBuilder },
        { DataTypes.BODY_COMPOSITION.changedDataRequestBuilder }) { p, d ->
        d.put("height_cm", p.num(DataType.BodyCompositionType.HEIGHT))
        d.put("body_fat_pct", p.num(DataType.BodyCompositionType.BODY_FAT))
        d.put("body_fat_kg", p.num(DataType.BodyCompositionType.BODY_FAT_MASS))
        d.put("skeletal_muscle_kg", p.num(DataType.BodyCompositionType.SKELETAL_MUSCLE_MASS))
        d.put("muscle_kg", p.num(DataType.BodyCompositionType.MUSCLE_MASS))
        d.put("water_l", p.num(DataType.BodyCompositionType.TOTAL_BODY_WATER))
        d.put("bmi", p.num(DataType.BodyCompositionType.BODY_MASS_INDEX))
        d.put("bmr_kcal", p.num(DataType.BodyCompositionType.BASAL_METABOLIC_RATE))
        p.num(DataType.BodyCompositionType.WEIGHT)
    },
    Kind("blood_pressure", DataTypes.BLOOD_PRESSURE, "mmHg",
        { DataTypes.BLOOD_PRESSURE.readDataRequestBuilder },
        { DataTypes.BLOOD_PRESSURE.changedDataRequestBuilder }) { p, d ->
        d.put("diastolic", p.num(DataType.BloodPressureType.DIASTOLIC))
        d.put("pulse", p.num(DataType.BloodPressureType.PULSE_RATE))
        p.num(DataType.BloodPressureType.SYSTOLIC)
    },
    Kind("blood_glucose", DataTypes.BLOOD_GLUCOSE, "mmol/L",
        { DataTypes.BLOOD_GLUCOSE.readDataRequestBuilder },
        { DataTypes.BLOOD_GLUCOSE.changedDataRequestBuilder }) { p, _ ->
        p.num(DataType.BloodGlucoseType.GLUCOSE_LEVEL)
    },
    Kind("body_temperature", DataTypes.BODY_TEMPERATURE, "°C",
        { DataTypes.BODY_TEMPERATURE.readDataRequestBuilder },
        { DataTypes.BODY_TEMPERATURE.changedDataRequestBuilder }) { p, _ ->
        p.num(DataType.BodyTemperatureType.BODY_TEMPERATURE)
    },
    Kind("water_intake", DataTypes.WATER_INTAKE, "ml",
        { DataTypes.WATER_INTAKE.readDataRequestBuilder },
        { DataTypes.WATER_INTAKE.changedDataRequestBuilder }) { p, _ ->
        p.num(DataType.WaterIntakeType.AMOUNT)
    },
)

/** A figure Samsung Health adds up per day. */
private class Total(
    val metric: String,
    val type: DataType,
    val request: () -> AggregateRequest.LocalTimeBuilder<*>,
    val convert: (Any) -> Double?,
)

private fun <T : Any> total(
    metric: String, type: DataType, op: () -> AggregateOperation<T, AggregateRequest.LocalTimeBuilder<T>>,
    convert: (Any) -> Double? = { number(it as Number) },
) = Total(metric, type, { op().requestBuilder }, convert)

private val TOTALS = listOf(
    total("Step count", DataTypes.STEPS, { DataType.StepsType.TOTAL }),
    total("Distance (m)", DataTypes.ACTIVITY_SUMMARY, { DataType.ActivitySummaryType.TOTAL_DISTANCE }),
    total("Active calories (kcal)", DataTypes.ACTIVITY_SUMMARY,
        { DataType.ActivitySummaryType.TOTAL_ACTIVE_CALORIES_BURNED }),
    total("Calories (kcal)", DataTypes.ACTIVITY_SUMMARY, { DataType.ActivitySummaryType.TOTAL_CALORIES_BURNED }),
    total("Active time (min)", DataTypes.ACTIVITY_SUMMARY, { DataType.ActivitySummaryType.TOTAL_ACTIVE_TIME },
        { (it as Duration).toMinutes().toDouble() }),
    total("Floors climbed", DataTypes.FLOORS_CLIMBED, { DataType.FloorsClimbedType.TOTAL }),
)

/** Collects items and sends them before a batch gets near the server's limits. */
private class Outbox(private val send: suspend (Batch) -> Unit) {
    private var batch = Batch()
    private var items = 0
    private var size = 0
    var sent = 0
        private set

    suspend fun sample(item: JSONObject) = add(batch.samples, item)
    suspend fun deleted(item: JSONObject) = add(batch.deleted, item)
    suspend fun daily(item: JSONObject) = add(batch.daily, item)

    private suspend fun add(list: JSONArray, item: JSONObject) {
        val length = item.toString().toByteArray().size
        // the list belongs to the current batch, so send only after adding to it
        list.put(item)
        items++
        size += length
        if (items >= 1000 || size >= 3_000_000) flush()
    }

    suspend fun flush() {
        if (items == 0) return
        send(batch)
        sent += items
        batch = Batch()
        items = 0
        size = 0
    }
}

object SamsungHealth : HealthSource {
    private val wanted: Set<Permission> =
        (KINDS.map { it.type } + TOTALS.map { it.type } + DataTypes.ENERGY_SCORE)
            .map { Permission.of(it, AccessType.READ) }.toSet()

    fun store(context: Context): HealthDataStore = HealthDataService.getStore(context)

    /** How many of the wanted record types may be read, and out of how many. */
    suspend fun access(context: Context): Pair<Int, Int> =
        store(context).getGrantedPermissions(wanted).size to wanted.size

    suspend fun ask(activity: android.app.Activity) {
        store(activity).requestPermissions(wanted, activity)
    }

    override suspend fun sync(context: Context, send: suspend (Batch) -> Unit, progress: (String) -> Unit): String {
        val store = store(context)
        val granted = store.getGrantedPermissions(wanted).map { it.dataType.name }.toSet()
        if (granted.isEmpty()) return "connected, but Samsung Health access is not allowed yet"
        val cursors = context.getSharedPreferences("cursors", Context.MODE_PRIVATE)
        fun cursor(key: String) = cursors.getLong(key, 0).takeIf { it > 0 }?.let(Instant::ofEpochSecond)
        fun save(key: String, at: Instant) = cursors.edit().putLong(key, at.epochSecond).apply()

        val started = Instant.now()
        val out = Outbox(send)
        val failed = mutableListOf<String>()
        val devices = mutableMapOf<String, String?>()

        suspend fun deviceName(id: String?): String? {
            if (id.isNullOrEmpty()) return null
            if (id !in devices) devices[id] = try {
                val d = store.getDeviceManager().getDevice(id)
                (d?.name?.takeIf { it.isNotBlank() } ?: d?.model)?.take(100)
            } catch (e: HealthDataException) {
                null
            }
            return devices[id] ?: id.take(100)
        }

        suspend fun sample(kind: Kind, p: HealthDataPoint): JSONObject {
            val data = JSONObject()
            val value = kind.fill(p, data)
            data.put("app", p.dataSource?.appId)
            p.zoneOffset?.let { data.put("utc_offset", it.id) }
            return JSONObject().put("type", kind.name).put("uid", p.uid)
                .put("start", p.startTime.toString()).put("end", p.endTime?.toString())
                .put("value", number(value)).put("unit", kind.unit)
                .put("device", deviceName(p.dataSource?.deviceId)).put("data", data)
        }

        /** One part failing (a type this phone lacks) must not stop the others. */
        suspend fun part(name: String, block: suspend () -> Unit) {
            progress("reading $name...")
            try {
                block()
            } catch (e: ResolvablePlatformException) {
                throw e
            } catch (e: HealthDataException) {
                failed += "$name (${e.errorCode})"
            } catch (e: CancellationException) {
                throw e
            }
        }

        /** Walks from the saved position to now, saving after each window so a stopped run resumes. */
        suspend fun windows(key: String, name: String, block: suspend (Instant, Instant) -> Unit) {
            var from = cursor(key)?.minus(OVERLAP) ?: BACKFILL_FROM
            val end = started.plus(Duration.ofDays(1))
            while (from < end) {
                val to = minOf(from.plus(WINDOW), end)
                progress("reading $name from ${from.toString().take(10)}...")
                block(from, to)
                out.flush()
                save(key, minOf(to, started))
                from = to
            }
        }

        for (kind in KINDS.filter { it.type.name in granted }) part(kind.name) {
            windows(kind.name, kind.name) { from, to ->
                var page: String? = null
                do {
                    val request = kind.read().setInstantTimeFilter(InstantTimeFilter.of(from, to)).setPageSize(PAGE)
                    page?.let { request.setPageToken(it) }
                    val response = store.readData(request.build())
                    for (p in response.dataList) out.sample(sample(kind, p))
                    page = response.pageToken
                } while (!page.isNullOrEmpty())
            }
        }

        // records edited or removed since the last run, however old they are
        for (kind in KINDS.filter { it.type.name in granted }) {
            val key = "changes.${kind.name}"
            val since = cursor(key)
            if (since == null) save(key, started) else part("changes to ${kind.name}") {
                var page: String? = null
                do {
                    val request = kind.changes().setPageSize(PAGE)
                        .setChangeTimeFilter(InstantTimeFilter.of(since.minus(Duration.ofHours(1)), started))
                    page?.let { request.setPageToken(it) }
                    val response = store.readChanges(request.build())
                    for (change in response.dataList) {
                        if (change.changeType == ChangeType.DELETE) {
                            change.deleteDataUid?.let { out.deleted(JSONObject().put("type", kind.name).put("uid", it)) }
                        } else {
                            change.upsertDataPoint?.let { out.sample(sample(kind, it)) }
                        }
                    }
                    page = response.pageToken
                } while (!page.isNullOrEmpty())
                out.flush()
                save(key, started)
            }
        }

        val zone = java.time.ZoneId.systemDefault()
        for (t in TOTALS.filter { it.type.name in granted }) part(t.metric) {
            windows("total.${t.metric}", t.metric) { from, to ->
                // whole local days only, or a part day would overwrite the full figure
                val first = from.atZone(zone).toLocalDate()
                val last = to.atZone(zone).toLocalDate()
                if (first < last) {
                    val request = t.request().setLocalTimeFilterWithGroup(
                        LocalTimeFilter.of(first.atStartOfDay(), last.atStartOfDay()),
                        LocalTimeGroup.of(LocalTimeGroupUnit.DAILY, 1))
                    for (row in store.aggregateData(request.build()).dataList) {
                        val value = (row.value as Any?)?.let(t.convert) ?: continue
                        if (value > 0) out.daily(JSONObject().put("date", row.getStartLocalDateTime().toLocalDate().toString())
                            .put("metric", t.metric).put("value", value))
                    }
                }
            }
        }

        if (DataTypes.ENERGY_SCORE.name in granted) part("energy score") {
            windows("total.energy", "energy score") { from, to ->
                val first = from.atZone(zone).toLocalDate()
                val last = to.atZone(zone).toLocalDate()
                if (first < last) {
                    var page: String? = null
                    do {
                        val request = DataTypes.ENERGY_SCORE.readDataRequestBuilder
                            .setLocalDateFilter(LocalDateFilter.of(first, last)).setPageSize(PAGE)
                        page?.let { request.setPageToken(it) }
                        val response = store.readData(request.build())
                        for (p in response.dataList) {
                            val value = p.num(DataType.EnergyScoreType.ENERGY_SCORE) ?: continue
                            out.daily(JSONObject().put("date", p.getStartLocalDateTime().toLocalDate().toString())
                                .put("metric", "Energy score").put("value", value))
                        }
                        page = response.pageToken
                    } while (!page.isNullOrEmpty())
                }
            }
        }

        out.flush()
        return buildString {
            append("sent ${out.sent} records (${granted.size} of ${wanted.map { it.dataType.name }.toSet().size} types allowed)")
            if (failed.isNotEmpty()) append("; could not read ${failed.joinToString()}")
        }
    }
}
