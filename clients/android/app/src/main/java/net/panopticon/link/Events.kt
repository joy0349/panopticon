package net.panopticon.link

import android.content.Context
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.time.Instant
import java.util.concurrent.TimeUnit

private const val BATCH = 500
private const val MOST_BYTES = 20L * 1024 * 1024 // offline for very long: keep the file bounded

/** One-time codes and sign-in links stay off the server (which checks again). */
object Redact {
    private val privateApps = Regex("authenticator|authy|aegis|2fa|otp|bitwarden|1password|keepass|lastpass|android\\.pass|dashlane", RegexOption.IGNORE_CASE)
    private val codeWords = Regex("\\b(code|otp|passcode|pass code|password|verification|verify|one[- ]time|2fa|pin|sign[- ]?in|log[- ]?in|security)\\b", RegexOption.IGNORE_CASE)
    private val code = Regex("\\b(?:[A-Z]-)?\\d(?:[ -]?\\d){3,7}\\b")
    private val resetLink = Regex("https?://\\S*(reset|verify|token|magic|confirm|auth)\\S*", RegexOption.IGNORE_CASE)

    fun clean(pkg: String, title: String, text: String): Pair<String, String> {
        if (privateApps.containsMatchIn(pkg)) return "" to "[hidden: password or sign-in app]"
        val secret = codeWords.containsMatchIn("$title\n$text")
        fun scrub(s: String) = resetLink.replace(if (secret) code.replace(s, "[code hidden]") else s, "[link hidden]")
        return scrub(title) to scrub(text)
    }
}

/** Events waiting to be sent, one JSON object per line in the app's private storage. */
object Events {
    private val lock = Any()
    private val sending = Mutex()
    private fun waiting(context: Context) = File(context.filesDir, "events.jsonl")
    private fun outgoing(context: Context) = File(context.filesDir, "events.sending")

    fun add(context: Context, kind: String, app: String = "", pkg: String = "", title: String = "", text: String = "",
            data: JSONObject? = null, at: Long = System.currentTimeMillis()) {
        if (!Settings(context).monitor) return
        val e = JSONObject().put("kind", kind).put("ts", Instant.ofEpochMilli(at).toString()).put("app", app)
            .put("package", pkg).put("title", title.take(600)).put("text", text.take(4000))
        data?.let { e.put("data", it) }
        synchronized(lock) {
            val file = waiting(context)
            if (file.length() < MOST_BYTES) file.appendText(e.toString() + "\n")
        }
    }

    fun count(context: Context): Int = synchronized(lock) {
        listOf(waiting(context), outgoing(context)).filter { it.exists() }.sumOf { f -> f.useLines { it.count() } }
    }

    /** Sends what is waiting. A file is deleted only once all of it was accepted; repeats are harmless. */
    suspend fun flush(context: Context): Int = sending.withLock {
        withContext(Dispatchers.IO) {
            val settings = Settings(context)
            var sent = 0
            repeat(2) {
                val out = outgoing(context)
                synchronized(lock) { if (!out.exists() && waiting(context).exists()) waiting(context).renameTo(out) }
                if (!out.exists()) return@repeat
                val lines = out.readLines()
                for (part in lines.chunked(BATCH)) {
                    val batch = JSONArray()
                    for (line in part) runCatching { JSONObject(line) }.getOrNull()?.let(batch::put) // a half-written line is dropped
                    if (batch.length() > 0) Server.sendPhone(settings, batch)
                    sent += batch.length()
                }
                out.delete()
            }
            sent
        }
    }

    fun schedule(context: Context) {
        val request = PeriodicWorkRequestBuilder<EventWorker>(15, TimeUnit.MINUTES)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork("phone-events", ExistingPeriodicWorkPolicy.KEEP, request)
    }
}

class EventWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result = try {
        if (Settings(applicationContext).monitor) {
            Monitor.rebind(applicationContext)
            DataUse.collect(applicationContext)
            Events.flush(applicationContext)
        }
        Result.success()
    } catch (e: Exception) {
        Result.retry()
    }
}
