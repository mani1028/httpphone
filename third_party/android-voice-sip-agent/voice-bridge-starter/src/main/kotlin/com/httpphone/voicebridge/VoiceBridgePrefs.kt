package com.httpphone.voicebridge

import android.content.Context

internal object VoiceBridgePrefs {
    private const val DRAFT = "httpphone_voice_bridge_pair_draft"

    fun adb(context: Context) =
        context.applicationContext.getSharedPreferences("httpphone_voice_bridge_adb", Context.MODE_PRIVATE)

    fun savePairingDraft(context: Context, port: String, code: String) {
        context.applicationContext.getSharedPreferences(DRAFT, Context.MODE_PRIVATE).edit()
            .putString("port", port)
            .putString("code", code)
            .apply()
    }

    fun loadPairingDraft(context: Context): Pair<String, String> {
        val p = context.applicationContext.getSharedPreferences(DRAFT, Context.MODE_PRIVATE)
        return p.getString("port", "").orEmpty() to p.getString("code", "").orEmpty()
    }

    fun setHintPairPort(context: Context, port: Int) {
        context.applicationContext.getSharedPreferences(DRAFT, Context.MODE_PRIVATE).edit()
            .putInt("hint_port", port)
            .apply()
    }

    fun hintPairPort(context: Context): Int =
        context.applicationContext.getSharedPreferences(DRAFT, Context.MODE_PRIVATE)
            .getInt("hint_port", 0)

    fun saveCodeOnly(context: Context, code: String) {
        val p = context.applicationContext.getSharedPreferences(DRAFT, Context.MODE_PRIVATE)
        p.edit()
            .putString("port", "")
            .putString("code", code)
            .remove("hint_port")
            .apply()
    }

    fun markWirelessPaired(context: Context) {
        context.applicationContext.getSharedPreferences(DRAFT, Context.MODE_PRIVATE).edit()
            .putBoolean("wireless_paired", true)
            .apply()
    }

    fun wirelessPaired(context: Context): Boolean =
        context.applicationContext.getSharedPreferences(DRAFT, Context.MODE_PRIVATE)
            .getBoolean("wireless_paired", false)

    fun setLastConnectPort(context: Context, port: Int) {
        if (port <= 0) return
        context.applicationContext.getSharedPreferences(DRAFT, Context.MODE_PRIVATE).edit()
            .putInt("last_connect_port", port)
            .apply()
    }

    fun lastConnectPort(context: Context): Int =
        context.applicationContext.getSharedPreferences(DRAFT, Context.MODE_PRIVATE)
            .getInt("last_connect_port", 0)

    fun setManualConnectPort(context: Context, port: Int) {
        context.applicationContext.getSharedPreferences(DRAFT, Context.MODE_PRIVATE).edit()
            .putInt("manual_connect_port", port)
            .putInt("last_connect_port", port)
            .apply()
    }

    fun manualConnectPort(context: Context): Int =
        context.applicationContext.getSharedPreferences(DRAFT, Context.MODE_PRIVATE)
            .getInt("manual_connect_port", 0)

    fun clearManualConnectPort(context: Context) {
        context.applicationContext.getSharedPreferences(DRAFT, Context.MODE_PRIVATE).edit()
            .remove("manual_connect_port")
            .apply()
    }

    fun clearAll(context: Context) {
        val app = context.applicationContext
        app.getSharedPreferences(DRAFT, Context.MODE_PRIVATE).edit().clear().apply()
        adb(app).edit().clear().apply()
    }

    /** At most one auto-reconnect per minute when the app returns to the foreground. */
    fun noteResumeReconnect(context: Context): Boolean {
        val prefs = context.applicationContext.getSharedPreferences(DRAFT, Context.MODE_PRIVATE)
        val now = System.currentTimeMillis()
        val last = prefs.getLong("last_resume_reconnect_ms", 0L)
        if (now - last < 60_000L) return false
        prefs.edit().putLong("last_resume_reconnect_ms", now).apply()
        return true
    }
}