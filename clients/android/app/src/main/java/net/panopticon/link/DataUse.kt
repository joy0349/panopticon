package net.panopticon.link

import android.app.AppOpsManager
import android.app.usage.NetworkStats
import android.app.usage.NetworkStatsManager
import android.content.Context
import android.net.NetworkCapabilities
import android.os.Process
import org.json.JSONObject
import java.time.LocalDate
import java.time.ZoneId

private const val LEAST = 100_000L // bytes in a day below this are not worth a row

/** Each app's data use per day, if "usage access" is granted. Re-sent for the last two days as it grows. */
object DataUse {
    fun allowed(context: Context): Boolean =
        context.getSystemService(AppOpsManager::class.java)
            .unsafeCheckOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), context.packageName) == AppOpsManager.MODE_ALLOWED

    fun collect(context: Context) {
        if (!allowed(context)) return
        val prefs = context.getSharedPreferences("datause", Context.MODE_PRIVATE)
        if (System.currentTimeMillis() - prefs.getLong("at", 0) < 3 * 3600_000) return
        val first = !prefs.contains("at")
        val zone = ZoneId.systemDefault()
        val stats = context.getSystemService(NetworkStatsManager::class.java)
        for (back in (if (first) 14 else 1) downTo 0) {
            val day = LocalDate.now(zone).minusDays(back.toLong())
            val from = day.atStartOfDay(zone).toInstant().toEpochMilli()
            val to = minOf(day.plusDays(1).atStartOfDay(zone).toInstant().toEpochMilli(), System.currentTimeMillis())
            val used = HashMap<Int, LongArray>() // uid -> wifi, mobile
            for ((i, transport) in listOf(NetworkCapabilities.TRANSPORT_WIFI, NetworkCapabilities.TRANSPORT_CELLULAR).withIndex()) {
                val found = try {
                    @Suppress("DEPRECATION")
                    stats.querySummary(if (i == 0) android.net.ConnectivityManager.TYPE_WIFI else android.net.ConnectivityManager.TYPE_MOBILE, null, from, to)
                } catch (e: Exception) {
                    continue
                }
                val bucket = NetworkStats.Bucket()
                while (found.hasNextBucket()) {
                    found.getNextBucket(bucket)
                    used.getOrPut(bucket.uid) { LongArray(2) }[i] += bucket.rxBytes + bucket.txBytes
                }
                found.close()
            }
            for ((uid, bytes) in used) {
                if (bytes.sum() < LEAST) continue
                val pkg = context.packageManager.getPackagesForUid(uid)?.firstOrNull() ?: "uid:$uid"
                Events.add(context, "data_use", appName(context, pkg), pkg,
                    data = JSONObject().put("wifi", bytes[0]).put("mobile", bytes[1]), at = from)
            }
        }
        prefs.edit().putLong("at", System.currentTimeMillis()).apply()
    }
}
