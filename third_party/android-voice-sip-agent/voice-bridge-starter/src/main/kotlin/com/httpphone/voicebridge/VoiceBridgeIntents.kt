package com.httpphone.voicebridge

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.Build
import android.provider.Settings
import androidx.annotation.RequiresApi

@RequiresApi(Build.VERSION_CODES.R)
object VoiceBridgeIntents {
    fun wirelessDebuggingOn(context: Context): Boolean = runCatching {
        Settings.Global.getInt(context.contentResolver, "adb_wifi_enabled", 0) == 1
    }.getOrDefault(false)

    /** Best-effort deep link into Wireless debugging (falls back to Developer options). */
    fun openWirelessDebugging(context: Context): Boolean {
        val pm = context.packageManager
        val intents = listOf(
            Intent("android.settings.WIRELESS_DEBUGGING_SETTINGS"),
            Intent().setComponent(
                ComponentName("com.android.settings", "com.android.settings.Settings\$WifiDebuggingSettingsActivity"),
            ),
            Intent().setComponent(
                ComponentName("com.android.settings", "com.android.settings.Settings\$DevelopmentSettingsDashboardActivity"),
            ),
            Intent(Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS),
        )
        for (raw in intents) {
            val intent = raw.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            if (intent.resolveActivity(pm) == null) continue
            runCatching {
                context.startActivity(intent)
                return true
            }
        }
        return false
    }

    fun onWifiNetwork(context: Context): Boolean {
        val cm = context.getSystemService(ConnectivityManager::class.java) ?: return false
        val network = cm.activeNetwork ?: return false
        val caps = cm.getNetworkCapabilities(network) ?: return false
        return caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
    }

    fun openWifiSettings(context: Context): Boolean {
        val intents = listOf(
            Intent(Settings.ACTION_WIFI_SETTINGS),
            Intent(Settings.ACTION_WIRELESS_SETTINGS),
        )
        for (raw in intents) {
            val intent = raw.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            if (intent.resolveActivity(context.packageManager) == null) continue
            runCatching {
                context.startActivity(intent)
                return true
            }
        }
        return false
    }
}