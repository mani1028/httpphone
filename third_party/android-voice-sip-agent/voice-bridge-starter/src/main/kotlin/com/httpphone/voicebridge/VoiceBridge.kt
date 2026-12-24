package com.httpphone.voicebridge

import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Handler
import android.os.Looper
import rikka.shizuku.Shizuku

/** In-app privileged helper (no separate manager APK). */
object VoiceBridge {
    private val mainHandler = Handler(Looper.getMainLooper())

    /** Host app hooks binder refresh after ADB-started Shizuku (e.g. PrivilegedBridge.onForeground). */
    var onHelperStarted: ((Context) -> Unit)? = null

    private fun onMain(context: Context, block: (Context) -> Unit) {
        val app = context.applicationContext
        if (Looper.myLooper() == Looper.getMainLooper()) block(app)
        else mainHandler.post { block(app) }
    }

    fun isHelperRunning(): Boolean = runCatching { Shizuku.pingBinder() }.getOrDefault(false)

    fun wirelessPaired(context: Context): Boolean = VoiceBridgePrefs.wirelessPaired(context)

    fun noteResumeReconnect(context: Context): Boolean = VoiceBridgePrefs.noteResumeReconnect(context)

    /** Clears stored ADB keys when MIUI will not remove httpphone from Paired devices. */
    fun resetWirelessPairing(context: Context) {
        val app = context.applicationContext
        VoiceBridgePrefs.clearAll(app)
        app.startForegroundService(VoiceBridgePairingService.stopIntent(app))
    }

    fun saveConnectPort(context: Context, port: Int) {
        VoiceBridgePrefs.setManualConnectPort(context, port)
    }

    fun wirelessDebuggingOn(context: Context): Boolean =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) VoiceBridgeIntents.wirelessDebuggingOn(context)
        else false

    fun openQuickPairHelp(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return
        onMain(context) { it.startActivity(VoiceBridgeQuickPairActivity.intent(it)) }
    }

    fun openSetup(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return
        context.startActivity(
            Intent(context, VoiceBridgeSetupActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
        )
    }

    /**
     * One tap: try saved wireless-debug connect, else watch mDNS + clipboard for port+code.
     * Android still shows the Pair popup once; user can copy the code and we pair without typing in HTTPPhone.
     */
    fun oneTapConnect(context: Context, onDone: ((Boolean, String) -> Unit)? = null) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) {
            onDone?.invoke(false, "Requires Android 11+")
            return
        }
        if (isHelperRunning()) {
            onDone?.invoke(true, "Voice helper already running")
            return
        }
        val app = context.applicationContext
        startHelperIfPossible(context) { ok, detail ->
            onMain(context) { mainApp ->
                if (ok) {
                    onDone?.invoke(true, detail)
                    return@onMain
                }
                if (wirelessPaired(mainApp)) {
                    mainApp.startForegroundService(VoiceBridgePairingService.reconnectIntent(mainApp))
                    onDone?.invoke(
                        false,
                        "httpphone is already paired — reconnecting helper. Keep Wireless debugging ON.",
                    )
                    return@onMain
                }
                mainApp.startForegroundService(VoiceBridgePairingService.oneTapIntent(mainApp))
                mainApp.startActivity(VoiceBridgeQuickPairActivity.intent(mainApp))
                onDone?.invoke(
                    false,
                    "Follow the short steps — enter code from the notification shade only; do not leave Settings.",
                )
            }
        }
    }

    /** Overlay + notification pairing; full setup screen only without draw-over permission. */
    fun beginSetup(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return
        val app = context.applicationContext
        app.startForegroundService(VoiceBridgePairingService.autoIntent(app))
        when {
            VoiceBridgeDevices.preferPairingForm() ->
                context.startActivity(VoiceBridgePairingDialogActivity.intent(context))
            VoiceBridgePairingOverlay.canDraw(context) ->
                VoiceBridgePairingOverlay.show(context, VoiceBridgePrefs.hintPairPort(app))
            else ->
                context.startActivity(VoiceBridgePairingDialogActivity.intent(context))
        }
        if (!VoiceBridgeIntents.openWirelessDebugging(context)) {
            context.startActivity(
                Intent(android.provider.Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            )
        }
    }

    /** After pairing or on resume: discover ADB, start bundled server, then reconnect Shizuku client. */
    fun startHelperIfPossible(context: Context, onDone: ((Boolean, String) -> Unit)? = null) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) {
            onDone?.invoke(false, "Requires Android 11+")
            return
        }
        if (isHelperRunning()) {
            onDone?.invoke(true, "already running")
            return
        }
        VoiceBridgeServer.start(context.applicationContext) { ok, detail ->
            if (ok) onHelperStarted?.invoke(context.applicationContext)
            onDone?.invoke(ok, detail)
        }
    }
}