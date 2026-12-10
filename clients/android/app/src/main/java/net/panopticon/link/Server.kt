package net.panopticon.link

import android.content.Context
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.URL
import javax.net.ssl.HttpsURLConnection

/** Where to send, kept in the app's private storage. */
class Settings(context: Context) {
    private val prefs = context.getSharedPreferences("server", Context.MODE_PRIVATE)
    var url: String
        get() = prefs.getString("url", "")!!
        set(v) = prefs.edit().putString("url", v.trim().trimEnd('/')).apply()
    var device: String
        get() = prefs.getString("device", "")!!
        set(v) = prefs.edit().putString("device", v.trim()).apply()
    var token: String
        get() = prefs.getString("token", "")!!
        set(v) = prefs.edit().putString("token", v.trim()).apply()
    /** ActivityWatch on this phone: whether to read it, its API key, and its port. */
    var aw: Boolean
        get() = prefs.getBoolean("aw", false)
        set(v) = prefs.edit().putBoolean("aw", v).apply()
    var awWeb: Boolean
        get() = prefs.getBoolean("awWeb", false)
        set(v) = prefs.edit().putBoolean("awWeb", v).apply()
    var awKey: String
        get() = prefs.getString("awKey", "")!!
        set(v) = prefs.edit().putString("awKey", v.trim()).apply()
    var awPort: Int
        get() = prefs.getInt("awPort", 5600)
        set(v) = prefs.edit().putInt("awPort", v).apply()
    /** Notifications and the phone's state. */
    var monitor: Boolean
        get() = prefs.getBoolean("monitor", false)
        set(v) = prefs.edit().putBoolean("monitor", v).apply()
    var lastResult: String
        get() = prefs.getString("last", "never synced")!!
        set(v) = prefs.edit().putString("last", v).apply()
}

/** One POST /api/ingest/health body. The server accepts 5000 items and 8 MB. */
class Batch(
    val samples: JSONArray = JSONArray(),
    val deleted: JSONArray = JSONArray(),
    val daily: JSONArray = JSONArray(),
) {
    fun json(): String = JSONObject().put("samples", samples).put("deleted", deleted).put("daily", daily).toString()
}

object Server {
    fun send(settings: Settings, batch: Batch): String = post(settings, "/api/ingest/health", batch.json())

    fun sendActivity(settings: Settings, events: JSONArray): String =
        post(settings, "/api/ingest/activity", JSONObject().put("events", events).toString())

    fun sendPhone(settings: Settings, events: JSONArray): String =
        post(settings, "/api/ingest/phone", JSONObject().put("events", events).toString())

    private fun post(settings: Settings, path: String, body: String): String {
        // the token is a password: never send it in clear text
        require(settings.url.startsWith("https://")) { "the server address must start with https://" }
        require(settings.token.isNotEmpty()) { "enter the device token first" }
        val conn = URL(settings.url + path).openConnection() as HttpsURLConnection
        try {
            conn.requestMethod = "POST"
            conn.instanceFollowRedirects = false
            conn.connectTimeout = 15_000
            conn.readTimeout = 60_000
            conn.doOutput = true
            val credentials = "${settings.device}:${settings.token}".toByteArray()
            conn.setRequestProperty("Authorization", "Basic " + Base64.encodeToString(credentials, Base64.NO_WRAP))
            conn.setRequestProperty("Content-Type", "application/json")
            conn.outputStream.use { it.write(body.toByteArray()) }
            val code = conn.responseCode
            if (code != 200) throw IOException(if (code == 401) "the server refused the token" else "server error $code")
            return conn.inputStream.use { it.readBytes().decodeToString() }
        } finally {
            conn.disconnect()
        }
    }
}
