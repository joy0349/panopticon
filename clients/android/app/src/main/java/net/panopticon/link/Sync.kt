package net.panopticon.link

import android.content.Context
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.samsung.android.sdk.health.data.error.HealthDataException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.text.DateFormat
import java.util.Date
import java.util.concurrent.TimeUnit
import kotlin.coroutines.cancellation.CancellationException

/** Reads health records and hands them over in batches. Returns what to tell the user. */
interface HealthSource {
    suspend fun sync(context: Context, send: suspend (Batch) -> Unit, progress: (String) -> Unit): String
}

object Sync {
    private val source: HealthSource = SamsungHealth
    private val running = Mutex() // the button and the background job must not overlap

    suspend fun run(context: Context, progress: (String) -> Unit = {}): Boolean = running.withLock {
        val settings = Settings(context)
        fun note(text: String) {
            settings.lastResult = "${DateFormat.getDateTimeInstance().format(Date())}: $text"
        }
        suspend fun send(batch: Batch) {
            withContext(Dispatchers.IO) { Server.send(settings, batch) }
        }
        val told = mutableListOf<String>()
        var ok = true
        // one source failing must not stop the other
        suspend fun part(read: suspend () -> String) {
            try {
                told += read()
            } catch (e: CancellationException) {
                note("stopped part way; the next sync carries on")
                throw e
            } catch (e: HealthDataException) {
                told += "Samsung Health: ${e.errorMessage ?: e.message} (${e.errorCode})"
                ok = false
            } catch (e: Exception) {
                told += e.message ?: e.javaClass.simpleName
                ok = false
            }
        }
        part {
            send(Batch()) // prove the address and token before reading anything
            source.sync(context, ::send, progress)
        }
        if (settings.aw) part {
            // reads over the network and parses a lot: off the screen's thread
            withContext(Dispatchers.IO) {
                ActivityWatch.sync(context, { events -> Server.sendActivity(settings, events) }, progress)
            }
        }
        if (settings.monitor) part {
            withContext(Dispatchers.IO) { DataUse.collect(context) }
            "sent ${Events.flush(context)} phone events"
        }
        note(told.joinToString("; "))
        ok
    }

    fun schedule(context: Context) {
        val request = PeriodicWorkRequestBuilder<SyncWorker>(6, TimeUnit.HOURS)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .build()
        WorkManager.getInstance(context)
            .enqueueUniquePeriodicWork("health-sync", ExistingPeriodicWorkPolicy.KEEP, request)
    }
}

class SyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork() = if (Sync.run(applicationContext)) Result.success() else Result.retry()
}
