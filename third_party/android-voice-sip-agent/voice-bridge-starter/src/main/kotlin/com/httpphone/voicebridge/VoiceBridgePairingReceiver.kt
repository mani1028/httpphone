package com.httpphone.voicebridge

import android.app.RemoteInput
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.annotation.RequiresApi

@RequiresApi(Build.VERSION_CODES.R)
class VoiceBridgePairingReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        val pending = goAsync()
        try {
            when (intent?.action) {
                ACTION_SHOW_OVERLAY -> {
                    val port = intent.getIntExtra(EXTRA_PORT, 0)
                    if (VoiceBridgeDevices.preferPairingForm()) {
                        context.startActivity(VoiceBridgePairingDialogActivity.intent(context, port))
                    } else {
                        VoiceBridgePairingOverlay.show(context, port)
                    }
                }
                ACTION_HIDE_OVERLAY -> VoiceBridgePairingOverlay.hide()
                ACTION_REPLY_COMBO -> onCombo(context, intent)
                ACTION_REPLY_CODE -> onCode(context, intent)
                ACTION_REPLY_PORT -> onPort(context, intent)
                ACTION_REPLY_CONNECT_PORT -> onConnectPort(context, intent)
            }
        } finally {
            pending.finish()
        }
    }

    private fun queuePair(context: Context, port: Int, code: String) {
        val app = context.applicationContext
        if (VoiceBridge.wirelessPaired(app)) {
            app.startForegroundService(VoiceBridgePairingService.reconnectIntent(app))
            return
        }
        app.startForegroundService(VoiceBridgePairingService.autoIntent(app, port))
        app.startForegroundService(VoiceBridgePairingService.pairIntent(app, port, code, null))
    }

    private fun onCombo(context: Context, intent: Intent) {
        val raw = RemoteInput.getResultsFromIntent(intent)?.getCharSequence(EXTRA_REMOTE_COMBO)?.toString().orEmpty()
        val app = context.applicationContext
        val parsed = VoiceBridgePairingService.parsePortAndCode(raw)
        if (parsed != null) {
            val (port, code) = parsed
            VoiceBridgePrefs.savePairingDraft(app, port.toString(), code)
            queuePair(app, port, code)
            return
        }
        onCode(context, intent, EXTRA_REMOTE_COMBO)
    }

    private fun onPort(context: Context, intent: Intent) {
        val raw = RemoteInput.getResultsFromIntent(intent)?.getCharSequence(EXTRA_REMOTE_PORT)?.toString().orEmpty()
        val port = raw.filter { it.isDigit() }.toIntOrNull() ?: return
        val app = context.applicationContext
        VoiceBridgePrefs.setHintPairPort(app, port)
        VoiceBridgePrefs.savePairingDraft(app, port.toString(), VoiceBridgePrefs.loadPairingDraft(app).second)
        context.startForegroundService(VoiceBridgePairingService.autoIntent(app, port))
    }

    private fun onConnectPort(context: Context, intent: Intent) {
        val raw = RemoteInput.getResultsFromIntent(intent)?.getCharSequence(EXTRA_REMOTE_CONNECT_PORT)?.toString().orEmpty()
        val port = VoiceBridgePairingService.parseConnectPort(raw) ?: return
        val app = context.applicationContext
        app.startForegroundService(VoiceBridgePairingService.connectPortIntent(app, port))
    }

    private fun onCode(context: Context, intent: Intent) = onCode(context, intent, EXTRA_REMOTE_CODE)

    private fun onCode(context: Context, intent: Intent, key: String) {
        val raw = RemoteInput.getResultsFromIntent(intent)?.getCharSequence(key)?.toString().orEmpty()
        val code = VoiceBridgePairingService.normalizePairCode(raw)
        if (code == null) {
            val parsed = VoiceBridgePairingService.parsePortAndCode(raw) ?: return
            val app = context.applicationContext
            VoiceBridgePrefs.savePairingDraft(app, parsed.first.toString(), parsed.second)
            queuePair(app, parsed.first, parsed.second)
            return
        }
        val app = context.applicationContext
        VoiceBridgePrefs.saveCodeOnly(app, code)
        var port = intent.getIntExtra(EXTRA_PORT, 0)
        if (port <= 0) port = VoiceBridgePrefs.hintPairPort(app)
        if (VoiceBridge.wirelessPaired(app)) {
            context.startForegroundService(VoiceBridgePairingService.reconnectIntent(app))
            return
        }
        if (port <= 0) {
            context.startForegroundService(VoiceBridgePairingService.waitForPortIntent(app, code))
            return
        }
        queuePair(app, port, code)
    }

    companion object {
        const val ACTION_SHOW_OVERLAY = "com.httpphone.voicebridge.SHOW_PAIRING_OVERLAY"
        const val ACTION_HIDE_OVERLAY = "com.httpphone.voicebridge.HIDE_PAIRING_OVERLAY"
        const val ACTION_REPLY_COMBO = "com.httpphone.voicebridge.REPLY_PAIR_COMBO"
        const val ACTION_REPLY_CODE = "com.httpphone.voicebridge.REPLY_PAIR_CODE"
        const val ACTION_REPLY_PORT = "com.httpphone.voicebridge.REPLY_PAIR_PORT"
        const val EXTRA_PORT = "pair_port"
        const val EXTRA_REMOTE_COMBO = "pair_combo_input"
        const val EXTRA_REMOTE_CODE = "pair_code_input"
        const val EXTRA_REMOTE_PORT = "pair_port_input"
        const val EXTRA_REMOTE_CONNECT_PORT = "adb_connect_port_input"
        const val ACTION_REPLY_CONNECT_PORT = "com.httpphone.voicebridge.REPLY_CONNECT_PORT"

        fun replyConnectPortIntent(context: Context) = explicit(context, ACTION_REPLY_CONNECT_PORT)

        fun showOverlayIntent(context: Context, hintPort: Int = 0) =
            explicit(context, ACTION_SHOW_OVERLAY).putExtra(EXTRA_PORT, hintPort)

        fun replyComboIntent(context: Context, hintPort: Int) =
            explicit(context, ACTION_REPLY_COMBO).putExtra(EXTRA_PORT, hintPort)

        fun replyCodeIntent(context: Context, hintPort: Int) =
            explicit(context, ACTION_REPLY_CODE).putExtra(EXTRA_PORT, hintPort)

        fun replyPortIntent(context: Context) = explicit(context, ACTION_REPLY_PORT)

        private fun explicit(context: Context, action: String) =
            Intent(context, VoiceBridgePairingReceiver::class.java)
                .setPackage(context.packageName)
                .setAction(action)
    }
}