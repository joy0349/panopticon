package net.panopticon.link

import android.app.Notification
import android.bluetooth.BluetoothDevice
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.media.AudioManager
import android.media.MediaMetadata
import android.media.session.MediaController
import android.media.session.MediaSessionManager
import android.media.session.PlaybackState
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.wifi.WifiInfo
import android.os.BatteryManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import org.json.JSONObject

fun appName(context: Context, pkg: String): String = try {
    context.packageManager.getApplicationLabel(context.packageManager.getApplicationInfo(pkg, 0)).toString()
} catch (e: PackageManager.NameNotFoundException) {
    pkg
}

/** Android keeps this running while notification access is granted, so it also watches the phone's
 *  state: power, screen, headphones, Bluetooth, Wi-Fi, ringer, apps, media and the hinge. */
class Monitor : NotificationListenerService() {
    companion object {
        private var live: Monitor? = null
        val running: Boolean get() = live != null

        /** Asks Android to start the listener if it is not running. */
        fun rebind(context: Context) {
            if (live == null) requestRebind(ComponentName(context, Monitor::class.java))
        }

        /** Sets the watchers up again, so that a newly granted permission counts. Main thread only. */
        fun restart(context: Context) = live?.onListenerConnected() ?: rebind(context)
    }

    private val main = Handler(Looper.getMainLooper())
    private val shown = LinkedHashMap<String, Int>() // notification key -> what it last said
    private val posted = HashMap<String, Long>()
    private val players = HashMap<MediaController, MediaController.Callback>()
    private var lastPlayed = ""
    private var power = ""
    private var wifi: String? = null
    private var hinge = ""
    private var receiver: BroadcastReceiver? = null
    private var network: ConnectivityManager.NetworkCallback? = null
    private var sessions: MediaSessionManager.OnActiveSessionsChangedListener? = null
    private var angle: SensorEventListener? = null

    private fun add(kind: String, title: String = "", text: String = "", app: String = "", pkg: String = "", data: JSONObject? = null) =
        Events.add(this, kind, app, pkg, title, text, data)

    override fun onNotificationPosted(sbn: StatusBarNotification) {
        if (sbn.packageName == packageName) return
        val n = sbn.notification
        // progress bars, players and "running in the background" are not news; summaries repeat their children
        if (sbn.isOngoing || n.flags and (Notification.FLAG_FOREGROUND_SERVICE or Notification.FLAG_GROUP_SUMMARY) != 0) return
        val extras = n.extras
        fun read(key: String) = extras.getCharSequence(key)?.toString() ?: ""
        val title = read(Notification.EXTRA_TITLE)
        val text = read(Notification.EXTRA_BIG_TEXT).ifEmpty { read(Notification.EXTRA_TEXT) }
            .ifEmpty { extras.getCharSequenceArray(Notification.EXTRA_TEXT_LINES)?.lastOrNull()?.toString() ?: "" }
        if (title.isEmpty() && text.isEmpty()) return
        val said = "$title\n$text".hashCode()
        if (shown[sbn.key] == said) return // re-posted unchanged
        shown.remove(sbn.key)
        shown[sbn.key] = said
        if (shown.size > 500) shown.remove(shown.keys.first())
        posted[sbn.key] = sbn.postTime
        if (posted.size > 500) posted.clear()
        val (t, x) = Redact.clean(sbn.packageName, title, text)
        val data = JSONObject().put("channel", n.channelId ?: "").put("category", n.category ?: "")
        Events.add(this, "notification", appName(this, sbn.packageName), sbn.packageName, t, x, data, sbn.postTime)
    }

    override fun onNotificationRemoved(sbn: StatusBarNotification, map: RankingMap?, reason: Int) {
        val since = posted.remove(sbn.key) ?: return
        shown.remove(sbn.key)
        val how = when (reason) {
            REASON_CLICK -> "opened"
            REASON_CANCEL, REASON_CANCEL_ALL -> "dismissed"
            else -> return
        }
        add("notification_end", how, app = appName(this, sbn.packageName), pkg = sbn.packageName,
            data = JSONObject().put("after_s", (System.currentTimeMillis() - since) / 1000))
    }

    override fun onInterruptionFilterChanged(filter: Int) {
        add("ringer", "do not disturb", if (filter == INTERRUPTION_FILTER_ALL) "off" else "on")
    }

    override fun onListenerConnected() {
        stop()
        live = this
        wifi = null
        power = ""
        hinge = ""
        lastPlayed = ""
        val got = object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) = received(intent)
        }
        val filter = IntentFilter().apply {
            listOf(Intent.ACTION_BATTERY_CHANGED, Intent.ACTION_SCREEN_ON, Intent.ACTION_SCREEN_OFF, Intent.ACTION_HEADSET_PLUG,
                BluetoothDevice.ACTION_ACL_CONNECTED, BluetoothDevice.ACTION_ACL_DISCONNECTED, AudioManager.RINGER_MODE_CHANGED_ACTION,
                Intent.ACTION_AIRPLANE_MODE_CHANGED, Intent.ACTION_SHUTDOWN).forEach(::addAction)
        }
        val packages = IntentFilter().apply {
            addAction(Intent.ACTION_PACKAGE_ADDED)
            addAction(Intent.ACTION_PACKAGE_REMOVED)
            addDataScheme("package")
        }
        if (Build.VERSION.SDK_INT >= 33) {
            // all of these come from the system
            registerReceiver(got, filter, Context.RECEIVER_EXPORTED)
            registerReceiver(got, packages, Context.RECEIVER_EXPORTED)
        } else {
            registerReceiver(got, filter)
            registerReceiver(got, packages)
        }
        receiver = got
        watchWifi()
        watchMedia()
        watchHinge()
        Events.schedule(applicationContext)
    }

    override fun onListenerDisconnected() {
        live = null
        stop()
    }

    override fun onDestroy() {
        live = null
        stop()
        super.onDestroy()
    }

    private fun stop() {
        receiver?.let { runCatching { unregisterReceiver(it) } }
        network?.let { runCatching { getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(it) } }
        sessions?.let { runCatching { getSystemService(MediaSessionManager::class.java).removeOnActiveSessionsChangedListener(it) } }
        angle?.let { getSystemService(SensorManager::class.java).unregisterListener(it) }
        players.forEach { (c, cb) -> c.unregisterCallback(cb) }
        players.clear()
        receiver = null
        network = null
        sessions = null
        angle = null
    }

    private fun received(intent: Intent) {
        when (intent.action) {
            Intent.ACTION_BATTERY_CHANGED -> {
                val level = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) * 100 / intent.getIntExtra(BatteryManager.EXTRA_SCALE, 100)
                val plugged = intent.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0
                // on plugging and unplugging, and every five points
                val now = "$plugged ${level / 5}"
                if (level >= 0 && now != power) {
                    power = now
                    add("power", if (plugged) "charging" else "on battery", "$level%", data = JSONObject().put("level", level).put("plugged", plugged))
                }
            }
            Intent.ACTION_SCREEN_ON -> add("screen", "on")
            Intent.ACTION_SCREEN_OFF -> add("screen", "off")
            Intent.ACTION_HEADSET_PLUG -> if (!isInitialSticky(intent)) add("audio", "wired headset", if (intent.getIntExtra("state", 0) == 1) "plugged in" else "unplugged")
            BluetoothDevice.ACTION_ACL_CONNECTED, BluetoothDevice.ACTION_ACL_DISCONNECTED -> {
                @Suppress("DEPRECATION")
                val device: BluetoothDevice? = intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE)
                val name = try { device?.name ?: "" } catch (e: SecurityException) { "" }
                add("bluetooth", name.ifEmpty { "a device" }, if (intent.action == BluetoothDevice.ACTION_ACL_CONNECTED) "connected" else "disconnected")
            }
            AudioManager.RINGER_MODE_CHANGED_ACTION -> add("ringer", "ringer", when (intent.getIntExtra(AudioManager.EXTRA_RINGER_MODE, -1)) {
                AudioManager.RINGER_MODE_SILENT -> "silent"
                AudioManager.RINGER_MODE_VIBRATE -> "vibrate"
                else -> "ring"
            })
            Intent.ACTION_AIRPLANE_MODE_CHANGED -> add("airplane", "airplane mode", if (intent.getBooleanExtra("state", false)) "on" else "off")
            Intent.ACTION_SHUTDOWN -> add("boot", "shutting down")
            Intent.ACTION_PACKAGE_ADDED, Intent.ACTION_PACKAGE_REMOVED -> {
                val pkg = intent.data?.schemeSpecificPart ?: return
                val replacing = intent.getBooleanExtra(Intent.EXTRA_REPLACING, false)
                if (intent.action == Intent.ACTION_PACKAGE_REMOVED && replacing) return
                val what = if (intent.action == Intent.ACTION_PACKAGE_REMOVED) "removed" else if (replacing) "updated" else "installed"
                add("app", what, app = appName(this, pkg), pkg = pkg)
            }
        }
    }

    private fun isInitialSticky(intent: Intent) = receiver?.isInitialStickyBroadcast == true

    private fun watchWifi() {
        fun note(name: String?) {
            if (name == wifi) return
            wifi = name
            if (name == null) add("wifi", "Wi-Fi", "disconnected") else add("wifi", "Wi-Fi", "connected", app = name)
        }
        fun ssid(caps: NetworkCapabilities): String {
            val raw = (if (Build.VERSION.SDK_INT >= 29) caps.transportInfo as? WifiInfo else null)?.ssid ?: ""
            return raw.trim('"').takeUnless { it == "<unknown ssid>" } ?: ""
        }
        val callback = if (Build.VERSION.SDK_INT >= 31) {
            object : ConnectivityManager.NetworkCallback(FLAG_INCLUDE_LOCATION_INFO) { // the name needs location permission
                override fun onCapabilitiesChanged(n: Network, caps: NetworkCapabilities) = note(ssid(caps))
                override fun onLost(n: Network) = note(null)
            }
        } else {
            object : ConnectivityManager.NetworkCallback() {
                override fun onCapabilitiesChanged(n: Network, caps: NetworkCapabilities) = note(ssid(caps))
                override fun onLost(n: Network) = note(null)
            }
        }
        val request = NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI).build()
        runCatching { getSystemService(ConnectivityManager::class.java).registerNetworkCallback(request, callback, main) }
            .onSuccess { network = callback }
    }

    private fun watchMedia() {
        val manager = getSystemService(MediaSessionManager::class.java)
        val me = ComponentName(this, Monitor::class.java)
        fun playing(c: MediaController) {
            if (c.playbackState?.state != PlaybackState.STATE_PLAYING) return
            val meta = c.metadata ?: return
            val title = meta.getString(MediaMetadata.METADATA_KEY_TITLE) ?: return
            val by = meta.getString(MediaMetadata.METADATA_KEY_ARTIST) ?: meta.getString(MediaMetadata.METADATA_KEY_ALBUM_ARTIST) ?: ""
            val now = "${c.packageName}\n$title\n$by"
            if (now == lastPlayed) return
            lastPlayed = now
            add("media", title, by, app = appName(this, c.packageName), pkg = c.packageName)
        }
        fun follow(found: List<MediaController>?) {
            players.forEach { (c, cb) -> c.unregisterCallback(cb) }
            players.clear()
            for (c in found ?: emptyList()) {
                val cb = object : MediaController.Callback() {
                    override fun onPlaybackStateChanged(state: PlaybackState?) = playing(c)
                    override fun onMetadataChanged(metadata: MediaMetadata?) = playing(c)
                }
                c.registerCallback(cb, main)
                players[c] = cb
                playing(c)
            }
        }
        val listener = MediaSessionManager.OnActiveSessionsChangedListener { follow(it) }
        runCatching {
            manager.addOnActiveSessionsChangedListener(listener, me, main)
            follow(manager.getActiveSessions(me))
        }.onSuccess { sessions = listener }
    }

    private fun watchHinge() {
        if (Build.VERSION.SDK_INT < 30) return
        val sensors = getSystemService(SensorManager::class.java)
        val sensor = sensors.getDefaultSensor(Sensor.TYPE_HINGE_ANGLE) ?: return
        val listener = object : SensorEventListener {
            override fun onSensorChanged(event: SensorEvent) {
                val degrees = event.values[0]
                val now = if (degrees < 20) "folded" else if (degrees > 150) "unfolded" else return
                if (now != hinge) {
                    hinge = now
                    add("hinge", now)
                }
            }
            override fun onAccuracyChanged(s: Sensor?, accuracy: Int) = Unit
        }
        sensors.registerListener(listener, sensor, SensorManager.SENSOR_DELAY_NORMAL, main)
        angle = listener
    }
}
