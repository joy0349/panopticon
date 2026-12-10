package net.panopticon.link

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.provider.Settings as AndroidSettings
import android.os.Bundle
import android.text.InputType
import android.view.WindowInsets
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.view.WindowManager
import com.samsung.android.sdk.health.data.error.HealthDataException
import com.samsung.android.sdk.health.data.error.ResolvablePlatformException
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

class MainActivity : Activity() {
    private val scope = MainScope()
    private var refresh: () -> Unit = {}

    override fun onResume() {
        super.onResume()
        refresh() // back from a settings screen
    }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, results: IntArray) {
        refresh()
        if (Settings(this).monitor) Monitor.restart(applicationContext)
    }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val settings = Settings(this)
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 48, 48, 48)
        }
        fun label(text: String) = TextView(this).apply { this.text = text }.also(column::addView)
        fun field(value: String, type: Int) = EditText(this).apply {
            setText(value)
            inputType = type
        }.also(column::addView)

        label("Server address")
        val url = field(settings.url, InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI)
        label("Device name (from the Devices page)")
        val device = field(settings.device, InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS)
        label("Device token")
        val token = field(settings.token, InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD)
        fun check(text: String, on: Boolean) = CheckBox(this).apply {
            this.text = text
            isChecked = on
        }.also(column::addView)
        val aw = check("Also send app use from ActivityWatch on this phone", settings.aw)
        label("ActivityWatch API key (ActivityWatch > API Authentication)")
        val awKey = field(settings.awKey, InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD)
        label("ActivityWatch port")
        val awPort = field(settings.awPort.toString(), InputType.TYPE_CLASS_NUMBER)
        val awWeb = check("Include web pages (may include private tabs)", settings.awWeb)
        val monitor = check("Monitor this phone: notifications, media, power, Wi-Fi, Bluetooth, apps, data use", settings.monitor)
        val allowed = TextView(this)
        fun showAllowed() {
            fun mark(ok: Boolean) = if (ok) "yes" else "no"
            fun has(p: String) = checkSelfPermission(p) == PackageManager.PERMISSION_GRANTED
            val listening = AndroidSettings.Secure.getString(contentResolver, "enabled_notification_listeners")?.contains("$packageName/") == true
            allowed.text = "Notification access: ${mark(listening)} | Monitor running: ${mark(Monitor.running)} | " +
                "Events waiting: ${Events.count(this)} | Usage access: ${mark(DataUse.allowed(this))} | " +
                "Bluetooth names: ${mark(Build.VERSION.SDK_INT < 31 || has(Manifest.permission.BLUETOOTH_CONNECT))} | " +
                "Wi-Fi names: ${mark(has(Manifest.permission.ACCESS_FINE_LOCATION) && has(Manifest.permission.ACCESS_BACKGROUND_LOCATION))}"
        }
        fun plain(text: String, action: () -> Unit) = Button(this).apply {
            this.text = text
            setOnClickListener { action() }
        }.also(column::addView)
        plain("Allow notification access") { startActivity(Intent(AndroidSettings.ACTION_NOTIFICATION_LISTENER_SETTINGS)) }
        plain("Allow usage access (data use)") { startActivity(Intent(AndroidSettings.ACTION_USAGE_ACCESS_SETTINGS)) }
        plain("Allow Bluetooth and Wi-Fi names") {
            val first = mutableListOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION)
            if (Build.VERSION.SDK_INT >= 31) first.add(Manifest.permission.BLUETOOTH_CONNECT)
            // "all the time" can only be asked for after location itself, on its own
            if (first.all { checkSelfPermission(it) == PackageManager.PERMISSION_GRANTED })
                requestPermissions(arrayOf(Manifest.permission.ACCESS_BACKGROUND_LOCATION), 2)
            else requestPermissions(first.toTypedArray(), 1)
        }
        column.addView(allowed)
        refresh = ::showAllowed
        showAllowed()
        val status = TextView(this).apply { text = settings.lastResult }
        val access = TextView(this)
        fun button(text: String, action: suspend () -> Unit) = Button(this).apply {
            this.text = text
            setOnClickListener {
                isEnabled = false
                scope.launch {
                    window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) // the first sync is long
                    try {
                        action()
                    } catch (e: ResolvablePlatformException) {
                        // Samsung Health is missing, old or not set up: it knows how to fix that
                        status.text = "Samsung Health: ${e.errorMessage}"
                        if (e.hasResolution) e.resolve(this@MainActivity)
                    } catch (e: HealthDataException) {
                        status.text = "Samsung Health: ${e.errorMessage} (${e.errorCode})"
                    } finally {
                        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                        isEnabled = true
                    }
                }
            }
        }.also(column::addView)
        suspend fun showAccess() {
            val (granted, total) = SamsungHealth.access(this)
            access.text = "Samsung Health access: $granted of $total types"
        }
        button("Choose Samsung Health access") {
            SamsungHealth.ask(this)
            showAccess()
        }
        column.addView(access)
        button("Save and sync now") {
            settings.url = url.text.toString()
            settings.device = device.text.toString()
            settings.token = token.text.toString()
            settings.aw = aw.isChecked
            settings.awKey = awKey.text.toString()
            settings.awPort = awPort.text.toString().toIntOrNull()?.takeIf { it in 1..65535 } ?: 5600
            settings.awWeb = awWeb.isChecked
            settings.monitor = monitor.isChecked
            if (settings.monitor) {
                Events.schedule(applicationContext)
                Monitor.restart(applicationContext)
            }
            Sync.schedule(applicationContext)
            status.text = "syncing..."
            if (SamsungHealth.access(this).first == 0) SamsungHealth.ask(this)
            showAccess()
            Sync.run(applicationContext) { runOnUiThread { status.text = it } }
            status.text = settings.lastResult
            refresh()
        }
        column.addView(status)

        scope.launch {
            try {
                showAccess()
            } catch (e: HealthDataException) {
                access.text = "Samsung Health: ${e.errorMessage} (${e.errorCode})"
            }
        }

        setContentView(ScrollView(this).apply {
            addView(column)
            // Android 15 draws behind the system bars
            setOnApplyWindowInsetsListener { view, insets ->
                val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.ime())
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                insets
            }
        })
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }
}
