package net.panopticon.link

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.Proxy
import java.net.URL
import java.net.URLEncoder
import java.time.Duration
import java.time.OffsetDateTime

private const val BATCH = 2000 // the server accepts 5000 events and 8 MB
private val OVERLAP: Duration = Duration.ofDays(1) // ActivityWatch fills in sessions late

/** App use and unlocks from the ActivityWatch app on this phone, read through its local API and sent to
 *  `POST /api/ingest/activity`. */
object ActivityWatch {
    suspend fun sync(context: Context, send: suspend (JSONArray) -> Unit, progress: (String) -> Unit): String {
        val settings = Settings(context)
        val positions = context.getSharedPreferences("activitywatch", Context.MODE_PRIVATE)
        val buckets = JSONObject(get(settings, "/api/0/buckets/"))
        var sent = 0
        var found = 0
        for (id in buckets.keys().asSequence().toList().sorted()) {
            val kind = when (buckets.getJSONObject(id).optString("type")) {
                "currentwindow" -> "phone"
                "os.lockscreen.unlocks" -> "unlock"
                "web.tab.current" -> if (settings.awWeb) "web" else continue
                else -> continue
            }
            found++
            progress("reading ActivityWatch: $id")
            var path = "/api/0/buckets/${URLEncoder.encode(id, "UTF-8")}/events?limit=-1"
            positions.getString(id, null)?.let {
                val from = OffsetDateTime.parse(it).minus(OVERLAP).toInstant().toString()
                path += "&start=" + URLEncoder.encode(from, "UTF-8")
            }
            val raw = JSONArray(get(settings, path))
            val events = (0 until raw.length()).map(raw::getJSONObject)
                .sortedBy { OffsetDateTime.parse(it.getString("timestamp")).toInstant() }
            for (part in events.chunked(BATCH)) {
                val batch = JSONArray()
                for (e in part) convert(kind, id, e)?.let(batch::put)
                if (batch.length() > 0) send(batch)
                // only after the server has them
                positions.edit().putString(id, part.last().getString("timestamp")).apply()
                sent += batch.length()
                progress("sent $sent ActivityWatch events")
            }
        }
        return if (found == 0) "ActivityWatch has no app use recorded yet" else "sent $sent ActivityWatch events"
    }

    private fun convert(kind: String, bucket: String, e: JSONObject): JSONObject? {
        val data = e.optJSONObject("data") ?: return null
        val seconds = e.optDouble("duration", 0.0)
        if ((seconds <= 0 && kind != "unlock") || data.optBoolean("incognito")) return null
        fun first(vararg keys: String) = keys.map { data.optString(it) }.firstOrNull { it.isNotEmpty() } ?: ""
        val app = if (kind == "web") "" else first("app", "appName", "package", "packageName")
        val title = if (kind == "web") "${first("title")}\n${first("url")}" else ""
        return JSONObject().put("kind", kind).put("bucket", bucket).put("start", e.getString("timestamp"))
            .put("duration", minOf(seconds, 86400.0)).put("app", app).put("title", title)
    }

    private fun get(settings: Settings, path: String): String {
        // this phone only: the key is never sent anywhere else
        val url = URL("http", "127.0.0.1", settings.awPort, path)
        val conn = url.openConnection(Proxy.NO_PROXY) as HttpURLConnection
        try {
            conn.instanceFollowRedirects = false
            conn.connectTimeout = 5_000
            conn.readTimeout = 60_000
            if (settings.awKey.isNotEmpty()) conn.setRequestProperty("Authorization", "Bearer ${settings.awKey}")
            val code = try {
                conn.responseCode
            } catch (e: IOException) {
                throw IOException("ActivityWatch is not answering: open it once, then sync again")
            }
            if (code == 401 || code == 403) throw IOException("ActivityWatch refused the API key")
            if (code != 200) throw IOException("ActivityWatch error $code")
            return conn.inputStream.use { it.readBytes().decodeToString() }
        } finally {
            conn.disconnect()
        }
    }
}
